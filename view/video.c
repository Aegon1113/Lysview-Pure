/* Upstream: https://github.com/Lystic317/lysviewv2.0/blob/3d4481ffd7759bb0c4a5098dffde387fb5875c3f/view/video.c
 * Video decoder via aaayd/SensusAuto.
 * Lysview Pure, modified 2026-12-28: Isolate decoder sessions, validate frames and coordinate shutdown with rendering.
 * See SOURCES.md and NOTICE.txt for authors and licenses.
 */
/* video.c - the unit's own H.264 decoder (Renesas OpenMAX IL, libomxr_core.dll), used the way the unit's DecoderFilterH264.dll
 * uses it, and the pictures it makes. From SensusAuto, whose decoder this is.
 *
 *   carplay.c -> queue -> [decoder thread] -> OMX -> [picture thread]: copy -> one of four pictures -> the drawing thread
 *
 * The parameter numbers and structures were read out of the unit's DLLs. Structures are arrays of 32-bit words here. */
#include "unit.h"
#include "h264.h"

enum { STATE_LOADED = 1, STATE_IDLE = 2, STATE_RUN = 3, CMD_STATE = 0 };
enum { P_VIDEO_INIT = 0x01000004, P_PORT = 0x02000001, P_FORMAT = 0x06000001, P_STORE_UNIT = 0x7F005000 };
enum { FLAG_EOS = 1, FLAG_END_OF_FRAME = 0x10, NV12 = 0x15, TRY_LATER = (int)0x80001011 };

typedef struct {                                       /* OMX_BUFFERHEADERTYPE */
  u32 size, version; u8 *data; u32 room, filled, offset; void *app, *platform, *in_private, *out_private, *mark, *mark_data;
  u32 ticks, pad, time_lo, time_hi, flags, out_port, in_port;
} omx_buffer;
typedef char buffer_check[__builtin_offsetof(omx_buffer, flags) == 0x40 && __builtin_offsetof(omx_buffer, ticks) == 0x30 ? 1 : -1];
typedef struct omx {                                   /* OMX_COMPONENTTYPE */
  u32 size, version; void *component, *app; void *get_version;
  int (*command)(struct omx *, u32, u32, void *);
  int (*get)(struct omx *, u32, void *); int (*set)(struct omx *, u32, void *);
  void *get_config, *set_config, *extension; int (*state)(struct omx *, u32 *); void *tunnel, *use;
  int (*allocate)(struct omx *, omx_buffer **, u32, void *, u32); int (*release)(struct omx *, u32, omx_buffer *);
  int (*empty)(struct omx *, omx_buffer *); int (*fill)(struct omx *, omx_buffer *);
} omx;
typedef char omx_check[__builtin_offsetof(omx, command) == 0x14 && __builtin_offsetof(omx, allocate) == 0x38 && __builtin_offsetof(omx, empty) == 0x40 ? 1 : -1];

/* ---- what is asked for ---- */
static struct { int w, h, x, y, cw, ch; } want, now;       /* now: what the open decoder was opened for */
static _Atomic int asked, wanted, stopped;                     /* asked: counts video_start and video_stop; wanted: 1 after a start */
static lock lk;
static HANDLE work, room, state_event, filled_event;
static _Atomic int initialized, unavailable;
_Atomic unsigned video_pictures;
_Atomic int video_failed;

/* ---- the queue from carplay.c ---- */
#define SLOTS 24
typedef struct { u8 *p; u32 n, cap, ts; int config; } packet;
static packet slot[SLOTS];
static u32 slot_in, slot_out, slots_full;

/* ---- the pictures ---- */
static u8 *picture[4];
static u32 picture_room;
static int pic_w, pic_h, newest = -1, showing = -1, is_fresh, picture_mode;

void video_push(const u8 *p, u32 n, u32 ts, int config)
{
  if (!initialized || unavailable || video_failed) return;
  lock_in(&lk);
  if (slot_in - slot_out >= SLOTS || !wanted) {
    if (slots_full++ < 5) LOGE("[video] a picture is lost: %s", wanted ? "the decoder does not keep up" : "nothing is started");
    lock_out(&lk);
    return;
  }
  u32 i = slot_in % SLOTS;
  if (slot[i].cap < n) {
    u32 cap = (n + 65536) & ~65535u;
    if (slot[i].p) ihu_free(slot[i].p);
    slot[i].p = ihu_alloc(cap);
    slot[i].cap = slot[i].p ? cap : 0;
  }
  if (slot[i].cap >= n) { copy_fast(slot[i].p, p, n); slot[i].n = n; slot[i].ts = ts; slot[i].config = config; slot_in++; }
  else { video_failed = 1; LOGE("[video] no memory for a picture of %u bytes", n); }
  lock_out(&lk);
  SetEvent(work);
}

int video_room(void)
{
  if (!initialized) return SLOTS;
  lock_in(&lk);
  int n = SLOTS - (int)(slot_in - slot_out);
  lock_out(&lk);
  return n;
}

/* ---- the decoder ---- */
static struct {
  HANDLE dll; int (*init)(void), (*deinit)(void), (*get)(omx **, const char *, void *, void *), (*release)(omx *), (*log_mode)(u32);
} lib;
#ifndef SECOND
int omx_open;                                          /* decoders of both copies of this file: OMX_Deinit ends it for all of them */
#else
extern int omx_open;
#endif
static omx *dec;
static _Atomic int taking;
static int generation;
static _Atomic u32 frame_session;
static _Atomic u32 at_state;
static _Atomic int broken;                            /* errors since the last picture */
#define PORT_WORDS 24
static u32 port[2][PORT_WORDS];
static u32 first_port;
#define MOST 32
static omx_buffer *in_all[MOST], *out_all[MOST];
static omx_buffer *in_free[MOST], *out_full[MOST];
static u32 in_put, in_got, out_put, out_got;
static u32 fed, fed_bytes, ready_told;

/* A handle address and even the buffer headers may be reused on the next open.
 * Pass a nonzero instance cookie via OMX pAppData. No callback dereferences a
 * header until its instance and its outstanding submission have been checked.
 * lk never spans an OMX call, which may complete inline. */
static u32 serial, cookie;
static omx *active;
static unsigned char pending_in[MOST], pending_out[MOST];
static int current_callback(omx *h, void *app)
{
  return h && h == active && cookie && (u32)app == cookie;
}
static int on_omx_event(omx *h, void *app, u32 event, u32 a, u32 b, void *p)
{
  (void)p;
  lock_in(&lk);
  if (!current_callback(h, app)) { lock_out(&lk); return 0; }
  int state_change = !event && a == CMD_STATE;
  if (state_change) at_state = b;
  if (event == 1 && a != 0x80001005u) broken++;
  lock_out(&lk);
  if (state_change) SetEvent(state_event);
  if (event == 1) LOGE("[video] the decoder reports error %x (%u)", a, b);
  else if (event == 3) LOG("[video] the decoder has new settings for port %u (%x)", a, b);
  else LOGD("[video] decoder event %u: %x %x", event, a, b);
  return 0;
}
static int buffer_index(omx_buffer *const *headers, omx_buffer *b)
{
  if (b) for (int i = 0; i < MOST; i++) if (headers[i] == b) return i;
  return -1;
}
static int on_emptied(omx *h, void *app, omx_buffer *b)
{
  lock_in(&lk);
  int i = picture_mode && current_callback(h, app) ? buffer_index(in_all, b) : -1;
  int ok = i >= 0 && pending_in[i] && in_put - in_got < MOST;
  if (ok) { pending_in[i] = 0; in_free[in_put++ % MOST] = b; }
  lock_out(&lk);
  if (ok) SetEvent(room);
  return 0;
}
static int on_filled(omx *h, void *app, omx_buffer *b)
{
  lock_in(&lk);
  int i = picture_mode && current_callback(h, app) ? buffer_index(out_all, b) : -1;
  int ok = i >= 0 && pending_out[i] && out_put - out_got < MOST;
  if (ok) { pending_out[i] = 0; out_full[out_put++ % MOST] = b; }
  lock_out(&lk);
  if (ok) SetEvent(filled_event);
  return 0;
}
static int submit_output(omx_buffer *b)
{
  lock_in(&lk);
  int i = buffer_index(out_all, b);
  if (!picture_mode || generation != asked) { lock_out(&lk); return 0; }
  if (i < 0 || pending_out[i]) { lock_out(&lk); return -1; }
  pending_out[i] = 1;
  lock_out(&lk);
  int e = dec->fill(dec, b);
  if (e) { lock_in(&lk); pending_out[i] = 0; lock_out(&lk); }
  return e;
}
static void *const callbacks[3] = { (void *)on_omx_event, (void *)on_emptied, (void *)on_filled };

static int go_to(u32 state, const char *name)
{
  ResetEvent(state_event);
  int e = dec->command(dec, CMD_STATE, state, 0);
  LOGD("[video] to state %s: %x", name, e);
  return e;
}
static int uncertain;
static int reached(u32 state, const char *name)
{
  for (u32 t = GetTickCount(); GetTickCount() - t < 2000; ) { if (at_state == state) return 1; WaitForSingleObject(state_event, 50); }
  uncertain = 1;
  LOGE("[video] the decoder does not reach the state %s", name);
  return 0;
}

static void show_port(const char *when, const u32 *p)
{
  LOG("[video] port %u, %s: %u buffers (at least %u) of %u bytes, %ux%u, row %d, rows %u, coding %x, colour %x", p[2], when, p[4], p[5], p[6], p[12], p[13], (int)p[14], p[15], p[19], p[20]);
}

static int shut(void)
{
  if (!dec) return 0;
  LOG("[video] closing the decoder, %u pictures were given to it, %u kB", fed, fed_bytes >> 10);
  /* Stop new leases before draining the buffer already owned by the picture
   * thread. Never release OMX memory under a stalled reader or driver. */
  lock_in(&lk); picture_mode = 0; frame_session = 0; newest = -1; lock_out(&lk);
  u32 start = GetTickCount();
  while (taking && GetTickCount() - start < 1000) Sleep(1);
  if (taking) { LOGE("[video] timed out waiting for picture copy"); return -1; }
  if (uncertain) return -1;
  if (at_state != STATE_RUN && at_state != STATE_IDLE && at_state != STATE_LOADED) return -1;
  if (at_state == STATE_RUN && (go_to(STATE_IDLE, "idle") || !reached(STATE_IDLE, "idle"))) return -1;
  if (at_state == STATE_IDLE && go_to(STATE_LOADED, "loaded")) return -1;
  for (int i = 0; i < MOST; i++) {
    if (in_all[i] && dec->release(dec, first_port, in_all[i])) {
      LOGE("[video] input %d not released", i); return -1;
    }
    in_all[i] = 0;
    if (out_all[i] && dec->release(dec, first_port + 1, out_all[i])) {
      LOGE("[video] output %d not released", i); return -1;
    }
    out_all[i] = 0;
  }
  if (!reached(STATE_LOADED, "loaded")) return -1;
  lock_in(&lk); active = 0; cookie = 0; lock_out(&lk);
  int e = lib.release(dec);
  if (e) { LOGE("[video] handle release failed %x", e); return -1; }
  int f = __sync_sub_and_fetch(&omx_open, 1) == 0 && lib.deinit ? lib.deinit() : 0;
  LOGD("[video] released: %x %x", e, f);
  if (f) { LOGE("[video] deinit failed %x", f); return -1; }
  dec = 0;
  return 0;
}

#define TRY(what, call) do { int e_ = (call); LOGD("[video] " what ": %x", e_); if (e_) { LOGE("[video] " what " failed: %x", e_); return 0; } } while (0)

static int open_decoder(int w, int h)
{
  u32 init[4] = { 16, 0 }, unit[4] = { 16, 0 };
  if (!lib.dll) {
    if (!(lib.dll = dll_load("libomxr_core.dll"))) return 0;
    lib.init = dll_function(lib.dll, "OMX_Init"); lib.deinit = dll_function(lib.dll, "OMX_Deinit");
    lib.get = dll_function(lib.dll, "OMX_GetHandle"); lib.release = dll_function(lib.dll, "OMX_FreeHandle"); lib.log_mode = dll_function(lib.dll, "OMXR_SetLogMode");
    if (!lib.init || !lib.get || !lib.release) { lib.dll = 0; return 0; }
  }
  if (lib.log_mode) lib.log_mode(0);
  broken = 0; at_state = STATE_LOADED;
  lock_in(&lk); in_put = in_got = out_put = out_got = 0; lock_out(&lk); fed = fed_bytes = ready_told = 0;
  TRY("OMX_Init", lib.init());
  if (!++serial) ++serial;
  if (lib.get(&dec, "OMX.RENESAS.VIDEO.DECODER.H264", (void *)serial, (void *)callbacks) || !dec) {
    dec = 0;
    if (lib.deinit) lib.deinit();
    return 0;
  }
  lock_in(&lk);
  memset(pending_in, 0, sizeof pending_in); memset(pending_out, 0, sizeof pending_out);
  active = dec; cookie = serial;
  lock_out(&lk);
  __sync_add_and_fetch(&omx_open, 1);
  TRY("video ports", dec->get(dec, P_VIDEO_INIT, init));
  first_port = init[3];
  LOGD("[video] %u ports from %u", init[2], init[3]);
  for (u32 i = 0; i < 2; i++) {
    u32 *p = port[i];
    memset(p, 0, sizeof port[i]);
    p[0] = 0x60; p[2] = first_port + i;
    TRY("port settings", dec->get(dec, P_PORT, p));
    show_port("as it was", p);
    p[12] = (u32)w; p[13] = (u32)h;
    if (i) { p[14] = (u32)((w + 31) & ~31); p[15] = (u32)((h + 31) & ~31); p[20] = NV12; }
    TRY("port settings wanted", dec->set(dec, P_PORT, p));
  }
  u32 f[7] = { 0x1C, 0, first_port + 1, 0, 0, NV12, 0 };
  int e = dec->set(dec, P_FORMAT, f);
  LOGD("[video] output colour NV12: %x", e);
  unit[2] = first_port;
  e = dec->get(dec, P_STORE_UNIT, unit);
  if (!e) { unit[3] = 0; e = dec->set(dec, P_STORE_UNIT, unit); }
  LOGD("[video] whole pictures at a time: %x", e);
  for (u32 i = 0; i < 2; i++) { port[i][0] = 0x60; port[i][2] = first_port + i; TRY("port settings read back", dec->get(dec, P_PORT, port[i])); show_port("now", port[i]); }
  if (port[0][4] > MOST || port[1][4] > MOST || !port[0][4] || !port[1][4]) { LOGE("[video] a number of buffers that cannot be"); return 0; }

  if (port[1][20] != NV12 || !port[0][6] || !port[1][6]) {
    LOGE("[video] incompatible port format or buffer size"); return 0;
  }
  if (go_to(STATE_IDLE, "idle")) return 0;
  for (u32 k = 0; k < 2; k++) for (u32 i = 0; i < port[k][4]; i++) {
    omx_buffer *b = 0;
    int r = dec->allocate(dec, &b, first_port + k, 0, port[k][6]);
    if (r || !b) { uncertain = 1; LOGE("[video] buffer %u of port %u: %x", i, first_port + k, r); return 0; }
    if (!i) LOGD("[video] buffers of port %u: header size %x version %x, %u bytes at %x", first_port + k, b->size, b->version, b->room, (u32)b->data);
    (k ? out_all : in_all)[i] = b;
    if (!k) { lock_in(&lk); in_free[in_put++ % MOST] = b; lock_out(&lk); }
  }
  if (!reached(STATE_IDLE, "idle")) return 0;
  if (go_to(STATE_RUN, "running") || !reached(STATE_RUN, "running")) return 0;
  lock_in(&lk); picture_mode = 1; frame_session = serial; lock_out(&lk);
  for (u32 i = 0; i < port[1][4]; i++) {
    int r = submit_output(out_all[i]);
    if (r) { LOGE("[video] giving output buffer %u: %x", i, r); return 0; }
  }
  LOG("[video] the decoder runs");
  return 1;
}

static omx_buffer *free_input(void)
{
  for (u32 t = GetTickCount(); GetTickCount() - t < 1000; ) {
    if (!wanted || generation != asked) return 0;
    omx_buffer *b = 0;
    lock_in(&lk); if (in_got != in_put) b = in_free[in_got++ % MOST]; lock_out(&lk);
    if (b) return b;
    WaitForSingleObject(room, 50);
  }
  LOGE("[video] the decoder has not taken a picture for a second");
  return 0;
}

/* one picture, or the stream's settings and the picture after them: in pieces if it is larger than a buffer */
static int give(const u8 *a, u32 an, const u8 *b, u32 bn, u32 ts)
{
  u32 at = 0, all = an + bn;
  u64 us = (u64)ts * 1000u;
  while (at < all) {
    omx_buffer *q = free_input();
    if (!q || !q->data || !q->room) return 0;
    u32 capacity = q->room < port[0][6] ? q->room : port[0][6];
    u32 n = 0;
    while (n < capacity && at < all) {
      const u8 *from = at < an ? a + at : b + (at - an);
      u32 k = at < an ? an - at : all - at;
      if (k > capacity - n) k = capacity - n;
      copy_fast(q->data + n, from, k);
      n += k; at += k;
    }
    q->filled = n; q->offset = 0; q->ticks = 0;
    q->time_lo = (u32)us; q->time_hi = (u32)(us >> 32);
    q->flags = at == all ? FLAG_END_OF_FRAME : 0;
    lock_in(&lk);
    int index = buffer_index(in_all, q);
    if (index < 0 || pending_in[index]) { lock_out(&lk); return 0; }
    pending_in[index] = 1;
    lock_out(&lk);
    int e;
    for (int i = 0; ; i++) {
      if (!wanted || generation != asked) return 0;
      e = dec->empty(dec, q);
      if (e != TRY_LATER || i >= 100) break;
      Sleep(5);
    }
    if (e) {
      LOGE("[video] the decoder does not take %u bytes: %x", n, e);
      lock_in(&lk);
      if (pending_in[index]) { pending_in[index] = 0; in_free[in_put++ % MOST] = q; }
      lock_out(&lk);
      return 0;
    }
  }
  fed++; fed_bytes += all;
  return 1;
}

/* ---- the thread that feeds the decoder ---- */
static DWORD decoder(void *unused)
{
  static u8 config[1024];
  packet current = {0};
  u32 config_n = 0, config_all = 0;
  int seen = 0, open = 0, bad = 0;
  (void)unused;
  touch_stack(16);
  for (;;) {
    WaitForSingleObject(work, 250);
    if (unavailable) { CloseHandle(work); return 0; }
    if (seen != asked) {
      seen = asked;
      if (shut()) goto stalled;
      config_n = config_all = 0; open = 0; bad = 0;
      lock_in(&lk);
      if (!wanted && seen == asked) {
        newest = -1; slot_out = slot_in;
        /* Keep normal packet storage warm, release peak-sized allocations.
         * The decoder is the sole owner of current and the queue is stopped. */
        for (int k = 0; k <= SLOTS; k++) {
          packet *item = k == SLOTS ? &current : &slot[k];
          if (item->cap > 65536) { ihu_free(item->p); memset(item, 0, sizeof *item); }
        }
      }
      stopped = seen;
      lock_out(&lk);
    }
    while (wanted && seen == asked) {
      /* Swap ownership under the lock. A restart can now flush the input
       * queue without recycling a buffer still in give(). */
      lock_in(&lk);
      if (seen != asked || slot_in == slot_out) { lock_out(&lk); break; }
      u32 i = slot_out++ % SLOTS;
      packet spare = current;
      current = slot[i]; slot[i] = spare;
      generation = seen;
      lock_out(&lk);
      if (!open) {
        lock_in(&lk); now = want; lock_out(&lk);
        open = open_decoder(now.w, now.h) ? 1 : -1;
        if (open < 0) { LOGE("[video] there will be no picture"); video_failed = 1; if (shut()) goto stalled; }
      }
      if (seen != asked || !wanted) break;
      if (current.config) {
        char h[200];
        LOG("[video] the stream's settings, %u bytes: %s", current.n, hex_text(h, sizeof h, current.p, current.n, 48));
        /* A phone may supply SPS and PPS as two separate packets. A newer
         * SPS replaces a pending set rather than accumulating stale headers. */
        h264_info info;
        h264_look(&info, current.p, current.n);
        if (info.sps) config_n = 0;
        if (current.n <= sizeof config - config_n) {
          memcpy(config + config_n, current.p, current.n);
          config_n += current.n; config_all = config_n;
        } else {
          config_n = config_all = 0;
          LOGE("[video] settings too large"); video_failed = 1;
        }
      } else if (open > 0) {
        if (fed < 3 || current.n > 200000) { char h[80]; LOGD("[video] picture %u, %u bytes, time %u: %s", fed, current.n, current.ts, hex_text(h, sizeof h, current.p, current.n, 16)); }
        if (give(config, config_n, current.p, current.n, current.ts)) { config_n = 0; bad = 0; } else bad++;
        if (seen != asked || !wanted) break;
        if (bad > 3 || broken > 20) {
          LOGE("[video] the decoder is started anew");
          if (shut()) goto stalled; open = 0; bad = 0; config_n = config_all;
        }
      }
    }
  }
stalled:
  LOGE("[video] shutdown stalled, retaining leased buffers");
  unavailable = video_failed = 1;
  return 0;
}

/* ---- the thread that takes the pictures ---- */
static void keep(const omx_buffer *b)
{
  const u32 *p = port[1];
  u32 row = p[14], rows = p[15] ? p[15] : p[13], w = (u32)now.cw, h = (u32)now.ch, t = GetTickCount(), need;
  static u32 slow, most, sum, count;
  int to;
  if (!row) row = (u32)((now.w + 31) & ~31);
  u32 x = (u32)now.x, y0 = (u32)now.y;
  if (!b->data || b->offset > b->room || !w || !h || w > FULL_W || h > FULL_H ||
      ((x | y0 | w | h) & 1) || row > 4096 || rows > 4096 || row < w || rows < h ||
      x > row - w || y0 > rows - h || b->filled > b->room - b->offset ||
      row * rows + row * ((y0 + h) / 2 - 1) + x + w > b->filled) {
    LOGE("[video] short or invalid NV12 picture: filled=%u room=%u", b->filled, b->room); return;
  }
  need = FULL_W * FULL_H * 3 / 2;
  if (!picture_room) {
    for (int i = 0; i < 4; i++) if (!picture[i] && !(picture[i] = ihu_alloc(need))) {
      LOGE("[video] no memory for pictures"); video_failed = 1; return;
    }
    picture_room = need;
  }
  lock_in(&lk);
  for (to = 0; to == newest || to == showing; to++) ;
  lock_out(&lk);
  const u8 *y = b->data + b->offset + row * (u32)now.y + (u32)now.x, *uv = b->data + b->offset + row * rows + row * (u32)(now.y / 2) + (u32)now.x;
  u8 *o = picture[to];
  for (u32 i = 0; i < h; i++, y += row, o += w) copy_fast(o, y, w);
  for (u32 i = 0; i < h / 2; i++, uv += row, o += w) copy_fast(o, uv, w);
  lock_in(&lk);
  if (generation != asked || !picture_mode) { lock_out(&lk); return; }
  pic_w = (int)w; pic_h = (int)h; newest = to; is_fresh = 1;
  video_pictures++;
  lock_out(&lk);
  t = GetTickCount() - t;
  if (t > most) most = t;
  sum += t;
  if (t > 15) slow++;
  if (++count == 300) { LOGD("[video] taking a picture over: %u ms on average, %u at most, %u of 300 over 15 ms", sum / 300, most, slow); count = sum = most = slow = 0; }
}

static DWORD taker(void *unused)
{
  (void)unused;
  touch_stack(8);
  for (;;) {
    WaitForSingleObject(filled_event, 250);
    for (;;) {
      omx_buffer *b = 0;
      lock_in(&lk);
      if (picture_mode && generation == asked && wanted && out_got != out_put) { b = out_full[out_got++ % MOST]; taking = 1; }
      lock_out(&lk);
      if (!b) break;
      if (b->filled) {
        if (!ready_told) { ready_told = 1; LOG("[video] first picture: %u bytes", b->filled); }
        broken = 0;                                    /* it copes */
        keep(b);
      } else LOGD("[video] an empty buffer has come out, flags %x", b->flags);
      b->filled = 0; b->offset = 0; b->flags = 0;
      int e = submit_output(b);
      if (e) { LOGE("[video] giving an output buffer back: %x", e); video_failed = 1; }
      taking = 0;
    }
  }
  return 0;
}

const u8 *video_take(const u8 **uv, int *w, int *h, int *fresh, u32 *session)
{
  const u8 *r = 0;
  if (!initialized) return 0;
  lock_in(&lk);
  if (newest >= 0 && frame_session) {
    *session = frame_session; *fresh = is_fresh || showing != newest;
    is_fresh = 0; showing = newest;
    r = picture[newest]; *w = pic_w; *h = pic_h; *uv = r + pic_w * pic_h;
  }
  lock_out(&lk);
  return r;
}

int video_current(u32 session) { return session && session == frame_session && !video_failed; }

static void threads(void)
{
  if (initialized || unavailable) return;
  lock_init(&lk);
  room = CreateEventW(0, 0, 0, 0); state_event = CreateEventW(0, 0, 0, 0); filled_event = CreateEventW(0, 0, 0, 0); work = CreateEventW(0, 0, 0, 0);
  HANDLE feed = 0, copy = 0;
  if (room && state_event && filled_event && work)
    feed = thread_start("decoder", decoder, 0, 256 * 1024, 246);
  if (feed) copy = thread_start("pictures", taker, 0, 128 * 1024, 246);
  if (!copy) {
    unavailable = video_failed = 1;
    if (feed) {
      /* The unpaired worker observes unavailable and exits. Do not close
       * its wait object until the wait has ended. */
      CloseHandle(feed);
    } else if (work) CloseHandle(work);
    if (room) CloseHandle(room);
    if (state_event) CloseHandle(state_event);
    if (filled_event) CloseHandle(filled_event);
    LOGE("[video] decoder workers unavailable");
    return;
  }
  CloseHandle(feed); CloseHandle(copy);
  initialized = 1;
}

void video_start(int w, int h, int x, int y, int cw, int ch)
{
  threads();
  if (!initialized || unavailable) { video_failed = 1; return; }
  lock_in(&lk);
  want.w = w; want.h = h; want.x = x; want.y = y; want.cw = cw; want.ch = ch;
  frame_session = 0; newest = -1; slot_out = slot_in; slots_full = 0; video_failed = 0; wanted = 1; asked++;
  lock_out(&lk);
  SetEvent(work);
}

void video_stop(void)
{
  if (!initialized) return;
  lock_in(&lk); frame_session = 0; newest = -1; wanted = 0; slot_out = slot_in; asked++; lock_out(&lk);
  SetEvent(work);
}


/* Poll from the CarPlay worker. A stalled driver must never block the UI
 * thread or trigger another session on top of unreleased resources. */
int video_blocked(void) { return unavailable; }
int video_drained(void) { return !wanted && stopped == asked && !unavailable; }
int video_prepare(void)
{
  if (!video_drained()) return 0;
  video_failed = 0;
  return 1;
}

void video_wait_stopped(void)
{
  if (!initialized) return;
  u32 t = GetTickCount();
  while (stopped != asked && GetTickCount() - t < 2500) Sleep(5);
  if (stopped != asked) LOGE("[video] shutdown not confirmed");
}
