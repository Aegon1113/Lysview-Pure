/* Upstream: https://github.com/Lystic317/lysviewv2.0/blob/3d4481ffd7759bb0c4a5098dffde387fb5875c3f/view/video.c
 * Video decoder via aaayd/SensusAuto.
 * Lysview Pure, modified 2026-12-30: Verify runtime NV12 changes before publishing decoder output.
 * See SOURCES.md and NOTICE.txt for authors and licenses.
 */
/* video.c - the unit's own H.264 decoder (Renesas OpenMAX IL, libomxr_core.dll), used the way the unit's DecoderFilterH264.dll
 * uses it, and the pictures it makes. From SensusAuto, whose decoder this is.
 *
 *   carplay.c -> queue -> [decoder thread] -> OMX -> [picture thread]: lease NV12 (or copy) -> the drawing thread
 *
 * The parameter numbers and structures were read out of the unit's DLLs. Structures are arrays of 32-bit words here. */
#include "unit.h"
#include "h264.h"

enum { STATE_LOADED = 1, STATE_IDLE = 2, STATE_RUN = 3, CMD_STATE = 0 };
enum { P_VIDEO_INIT = 0x01000004, P_PORT = 0x02000001, P_FORMAT = 0x06000001, P_STORE_UNIT = 0x7F005000 };
enum { FLAG_EOS = 1, FLAG_END_OF_FRAME = 0x10, NV12 = 0x15, TRY_LATER = (int)0x80001011 };
enum { FLAG_DECODE_ONLY = 4, FLAG_CORRUPT = 8, FLAG_CONFIG = 0x80, PORT_CHANGED = 3 };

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
/* The worker can block inside a synchronous driver call. Poll only its last
 * progress timestamp from other threads. A timeout never transfers ownership. */
enum { START_STATE_MS = 2000, DRAIN_STATE_MS = 3500, DRAIN_STUCK_MS = 4000 };
static _Atomic u32 drain_progress;
static void draining(void)
{
  u32 tick = GetTickCount();
  drain_progress = tick ? tick : ~0u;   /* reserve zero, including at wrap */
}
_Atomic unsigned video_pictures;
_Atomic int video_failed;

/* ---- the queue from carplay.c ---- */
#define SLOTS 24
typedef struct { u8 *p; u32 n, cap, ts, prefix; int idr; } packet;
static packet slot[SLOTS];
static u32 slot_in, slot_out, slots_full;

/* ---- the pictures ---- */
/* One CPU producer, one published frame and one protected by the renderer.
 * The latter two may coincide. At most two indices are ever excluded. */
enum { CPU_PICTURES = 3 };
static u8 *picture[CPU_PICTURES];
static u32 picture_room;
static int pic_w, pic_h, newest = -1, showing = -1, is_fresh, picture_mode;
/* A static page can have no further output until tapped. Identify the
 * exact buffer that reached a completed draw. A later callback, even
 * one discarded at a surface boundary, makes it ineligible. All under lk. */
static u32 last_output, taking_output, kept_output, still_session, take_baseline;
_Atomic unsigned video_repaints;
/* Keep the oldest outstanding timestamp across coalesced publications.
 * Clearing it when the renderer actually takes the frame lets the GUI
 * detect a lost Qt notification without another pixel buffer. */
_Atomic u32 video_queued_at;
enum { FRESH_OUTPUT = 1, REVALIDATED_STILL = 2 };

static void queued(int kind)
{
  is_fresh = kind;
  if (!video_queued_at) {
    u32 now = GetTickCount();
    video_queued_at = now ? now : ~0u;
  }
}

int video_waiting(void)
{
  u32 start = video_queued_at;
  return start && GetTickCount() - start >= 64 && video_queued_at == start;
}

void video_push(u8 **p, u32 *capacity, u32 n, u32 ts, u32 prefix, int idr)
{
  if (!initialized || unavailable || video_failed || !*p || !n || n > *capacity || prefix > n) return;
  lock_in(&lk);
  if (slot_in - slot_out >= SLOTS || !wanted) {
    if (slots_full++ < 5) LOGE("[video] a picture is lost: %s", wanted ? "the decoder does not keep up" : "nothing is started");
    lock_out(&lk);
    return;
  }
  /* Producer and feeder both swap whole, private allocations. The worker
   * detaches its current packet before leaving this lock, even on restart. */
  packet *dst = &slot[slot_in % SLOTS];
  packet spare = *dst;
  *dst = (packet){ *p, n, *capacity, ts, prefix, idr };
  *p = spare.p;
  *capacity = spare.cap;
  slot_in++;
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
/* The allocation contract in port[] never changes while a pool exists.
 * Only the picture worker refreshes its sampling geometry. A notification
 * suspends presentation immediately, even when a GL read is in flight. */
static u32 raster[PORT_WORDS], output_notice, suspended_session, pool_room;
static int watch_output;
#define MOST 32
static omx_buffer *in_all[MOST], *out_all[MOST];
static omx_buffer *in_free[MOST], *out_full[MOST];
/* Layout ownership starts at the output callback, before the picture
 * thread can dequeue or copy a frame. Guard both tokens with lk. */
static u32 out_layout[MOST], picture_layout;
/* Only the picture thread resubmits output. Retain at most one latest
 * and one GPU reader. Displaced buffers are retired under lk, never from GL. */
static omx_buffer *latest, *reader, *retired[MOST];
static u32 retire_in, retire_out;
static _Atomic int reading;
static void replace_latest(omx_buffer *b)
{
  if (latest && latest != reader) retired[retire_in++ % MOST] = latest;
  latest = b;
}
static u32 in_put, in_got, out_put, out_got;
static u32 fed, fed_bytes, ready_told;

/* A handle address and even the buffer headers may be reused on the next open.
 * Pass a nonzero instance cookie via OMX pAppData. No callback dereferences a
 * header until its instance and its outstanding submission have been checked.
 * lk never spans an OMX call, which may complete inline. */
static u32 serial, cookie, presentation;
static omx *active;
/* A timed-out FreeBuffer may still complete successfully. Only the
 * pending Loaded acknowledgement may pass through this separate route.
 * It cannot change the active decoder state or enqueue a buffer. */
static omx *collecting;
static u32 collecting_id;
static _Atomic int collected_loaded;
static int callback_fault, track_buffers, awaiting_input;
static unsigned char pending_in[MOST], pending_out[MOST], old_raster[MOST];
static int current_callback(omx *h, void *app)
{
  return h && h == active && cookie && (u32)app == cookie;
}
static int on_omx_event(omx *h, void *app, u32 event, u32 a, u32 b, void *p)
{
  (void)p;
  lock_in(&lk);
  if (h && h == collecting && collecting_id == (u32)app && !event && a == CMD_STATE && b == STATE_LOADED) {
    collected_loaded = 1;
    lock_out(&lk);
    SetEvent(state_event);
    return 0;
  }
  if (!current_callback(h, app)) { lock_out(&lk); return 0; }
  int state_change = !event && a == CMD_STATE;
  if (state_change) at_state = b;
  if (event == 1 && a != 0x80001005u) broken++;
  if (event == 1 || event == PORT_CHANGED) callback_fault = 1;
  int refresh = event == PORT_CHANGED && watch_output && (a == first_port + 1 || a == ~0u);
  if (refresh) {
    if (!output_notice) suspended_session = frame_session;
    if (!++output_notice) ++output_notice;
    frame_session = 0;
  }
  lock_out(&lk);
  if (refresh) SetEvent(filled_event);
  if (state_change) SetEvent(state_event);
  if (event == 1) LOGE("[video] the decoder reports error %x (%u)", a, b);
  else if (event == PORT_CHANGED) LOG("[video] the decoder has new settings for port %u (%x)", a, b);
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
  if (!track_buffers || !current_callback(h, app)) { lock_out(&lk); return 0; }
  int i = buffer_index(in_all, b);
  int returned = i >= 0 && pending_in[i];
  if (returned) pending_in[i] = 0;
  else callback_fault = 1;
  int ok = returned && picture_mode && in_put - in_got < MOST;
  if (ok) in_free[in_put++ % MOST] = b;
  lock_out(&lk);
  if (ok) SetEvent(room);
  return 0;
}
static int on_filled(omx *h, void *app, omx_buffer *b)
{
  lock_in(&lk);
  if (!track_buffers || !current_callback(h, app)) { lock_out(&lk); return 0; }
  int i = buffer_index(out_all, b);
  int returned = i >= 0 && pending_out[i];
  if (returned) pending_out[i] = 0;
  else callback_fault = 1;
  int ok = returned && picture_mode && out_put - out_got < MOST;
  if (ok && awaiting_input && b->filled) {
    /* A component publishing data before any new bitstream input has
     * retained an old image. Do not render it or trust the pool again. */
    callback_fault = video_failed = 1;
    ok = 0;
  }
  if (ok) {
    /* A pre-change submission may complete after the new settings are
     * visible. Its bytes do not carry a trustworthy new stride. Return it
     * on the ordinary worker, just like a frame from a retired surface. */
    int discard = old_raster[i] || (b->flags & (FLAG_DECODE_ONLY | FLAG_CORRUPT | FLAG_CONFIG));
    if (!discard && b->filled) last_output = out_put + 1;
    out_layout[out_put % MOST] = picture_layout - (u32)discard;
    out_full[out_put++ % MOST] = b;
  }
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
  old_raster[i] = 0;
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
static int reached(u32 state, const char *name, int closing)
{
  /* Never repeat a pending state command. A late callback is accepted only
   * through current_callback(), with this handle and this instance cookie. */
  if (closing) draining();
  u32 t = GetTickCount(), limit = closing ? DRAIN_STATE_MS : START_STATE_MS;
  for (;;) {
    u32 elapsed = GetTickCount() - t;
    if (at_state == state) {
      if (closing && elapsed >= START_STATE_MS)
        LOG("[video] late shutdown confirmation: %s after %u ms", name, elapsed);
      return 1;
    }
    if (elapsed >= limit) break;
    WaitForSingleObject(state_event, 50);
  }
  uncertain = 1;
  LOGE("[video] the decoder does not reach the state %s", name);
  return 0;
}

static void show_port(const char *when, const u32 *p)
{
  LOG("[video] port %u, %s: %u buffers (at least %u) of %u bytes, %ux%u, row %d, rows %u, coding %x, colour %x", p[2], when, p[4], p[5], p[6], p[12], p[13], (int)p[14], p[15], p[19], p[20]);
}

/* Only a decoder which has actually reached Idle, relinquished all GPU
 * and CPU readers and accepted Loaded may enter this path. A single
 * release lane owns its own immutable snapshot. It never reads dec, lk,
 * the live queues, or the current cookie. A late success can finish the
 * remaining submissions in order. No header is ever submitted twice. */
enum { RETURN_LIMIT_MS = 1500, RETURN_GRACE_MS = 750, DENIED_GRACE_MS = 2250,
       REPROJECT_GRACE_MS = 6000, PARK_MS = 2500, POOL_LIMIT = 12 * 1024 * 1024 };
typedef struct {
  omx_buffer *header;
  u32 port, base, bytes;
} release_item;
static struct {
  HANDLE begin, complete;
  omx *owner;
  u32 id, count;
  release_item items[2*MOST];
  _Atomic int done;
  _Atomic u32 confirmed;
  int error;
} batch;
static int refuse_open, parked, expired_reader;   /* decoder thread only */
static _Atomic int can_park, quitting, pinned, awaiting_release, cleaning_reader;
static u32 unresolved_from, isolated_at, parked_at;

static DWORD return_worker(void *unused)
{
  (void)unused;
  for (;;) {
    if (WaitForSingleObject(batch.begin, 0xffffffffu)) continue;
    int error = 0;
    for (u32 i = 0; i < batch.count; ++i) {
      const release_item *item = &batch.items[i];
      error = batch.owner->release(batch.owner, item->port, item->header);
      if (error) break;
      batch.confirmed = i + 1;
    }
    batch.error = error;
    batch.done = 1;
    SetEvent(batch.complete);
    if (error) return 0;
  }
}

static int make_lane(void)
{
  if (batch.begin) return 1;
  batch.begin = CreateEventW(0, 0, 0, 0);
  batch.complete = CreateEventW(0, 0, 0, 0);
  HANDLE th = batch.begin && batch.complete ?
      thread_start("buffer-return", return_worker, 0, 128 * 1024, 246) : 0;
  if (th) { CloseHandle(th); return 1; }
  if (batch.begin) CloseHandle(batch.begin);
  if (batch.complete) CloseHandle(batch.complete);
  batch.begin = batch.complete = 0;
  return 0;
}

static int overlap(u32 a, u32 n, u32 b, u32 m)
{
  return n && m && (a <= b ? b-a < n : a-b < m);
}
static int conflicts(omx_buffer *b)
{
  /* The snapshot contains integer ranges, so no abandoned header or
   * payload has to be dereferenced to check the new allocation. */
  if (!b) return 1;
  for (u32 i = unresolved_from; i < batch.count; ++i) {
    const release_item *old = &batch.items[i];
    if (overlap((u32)b, sizeof *b, (u32)old->header, sizeof *b) ||
        overlap((u32)b, sizeof *b, old->base, old->bytes)) return 1;
  }
  if (!b->data || !b->room) return 1;
  for (u32 i = unresolved_from; i < batch.count; ++i) {
    const release_item *old = &batch.items[i];
    if (overlap((u32)b->data, b->room, (u32)old->header, sizeof *b) ||
        overlap((u32)b->data, b->room, old->base, old->bytes)) return 1;
  }
  return 0;
}

/* A second failed pool, incomplete initialization or failed worker creation
 * cannot allocate another quarantine lane. Stop on the first error. */
static int release_sync(void)
{
  for (int i = 0; i < MOST; ++i) for (int p = 0; p < 2; ++p) {
    omx_buffer **slotp = p ? out_all+i : in_all+i;
    if (!*slotp) continue;
    draining();
    if (dec->release(dec, first_port+p, *slotp)) return -1;
    *slotp = 0;
  }
  return 0;
}

/* 0 = all returned, 1 = an isolated idle instance, -1 = fail closed. */
static int release_pool(int idle)
{
  if (!idle || pinned || !batch.begin) return release_sync();
  batch.owner = dec;
  batch.id = cookie;
  batch.count = 0;
  u32 bytes = 0;
  for (int i = 0; i < MOST; ++i) for (int p = 0; p < 2; ++p) {
    omx_buffer *b = p ? out_all[i] : in_all[i];
    if (!b) continue;
    if (!b->data || !b->room || b->room > POOL_LIMIT-bytes) return release_sync();
    bytes += b->room;
    batch.items[batch.count++] = (release_item){b, first_port+p, (u32)b->data, b->room};
  }
  batch.confirmed = 0; batch.done = 0;
  draining();
  ResetEvent(batch.complete);
  SetEvent(batch.begin);
  u32 started_at = GetTickCount();
  while (!batch.done) {
    u32 elapsed = GetTickCount()-started_at;
    if (elapsed >= RETURN_LIMIT_MS) break;
    WaitForSingleObject(batch.complete, RETURN_LIMIT_MS-elapsed);
  }
  int finished = batch.done;
  if (finished && !batch.error) {
    memset(in_all, 0, sizeof in_all); memset(out_all, 0, sizeof out_all);
    return 0;
  }
  unresolved_from = batch.confirmed;
  if (unresolved_from > batch.count) return -1;
  /* Neither an error nor a timeout authorizes resubmission. Retain the
   * handle until the *original* worker has returned every buffer and this
   * exact component has acknowledged Loaded, in either order. */
  lock_in(&lk);
  collecting = dec; collecting_id = cookie;
  collected_loaded = at_state == STATE_LOADED;
  active = 0; cookie = 0; frame_session = 0; picture_mode = 0;
  latest = reader = 0; newest = -1; is_fresh = 0; video_queued_at = 0;
  in_put = in_got = out_put = out_got = retire_in = retire_out = 0;
  memset(in_all, 0, sizeof in_all); memset(out_all, 0, sizeof out_all);
  memset(in_free, 0, sizeof in_free); memset(out_full, 0, sizeof out_full);
  memset(retired, 0, sizeof retired);
  memset(pending_in, 0, sizeof pending_in); memset(pending_out, 0, sizeof pending_out);
  at_state = 0;
  lock_out(&lk);
  pinned = 1; isolated_at = GetTickCount(); dec = 0; drain_progress = 0;
  LOG("[video] isolated idle decoder %u: %s, result %x, %u headers unconfirmed",
      batch.id, finished ? "return failed" : "return timeout",
      finished ? batch.error : 0, batch.count-unresolved_from);
  return 1;
}

/* Only the feed thread releases components, never the UI, callbacks or
 * the buffer worker. OMX_Deinit is forbidden while any handle remains. */
static int release_handle(omx *h)
{
  draining();
  int e = lib.release(h);
  if (e) { LOGE("[video] handle release failed %x", e); return -1; }
  draining();
  int f = __sync_sub_and_fetch(&omx_open, 1) == 0 && lib.deinit ? lib.deinit() : 0;
  LOGD("[video] released: %x %x", e, f);
  if (f) { LOGE("[video] deinit failed %x", f); return -1; }
  return 0;
}

static int collect_late(u32 grace)
{
  if (!pinned || dec) return 0;
  while (grace && !quitting && (!batch.done || !collected_loaded) &&
         GetTickCount()-isolated_at < grace) {
    if (batch.done && batch.error) return 0;
    WaitForSingleObject(batch.done ? state_event : batch.complete, 25);
  }
  if (!batch.done || batch.error || batch.confirmed != batch.count || !collected_loaded) return 0;
  lock_in(&lk);
  collecting = 0; collecting_id = 0;
  lock_out(&lk);
  if (release_handle(batch.owner)) return -1;
  LOG("[video] reclaimed isolated decoder %u: all %u headers returned", batch.id, batch.count);
  pinned = 0; batch.owner = 0; drain_progress = 0;
  return 0;
}

static int park_intent(void)
{
  return !quitting && !video_failed && carplay_wanted() && carplay_link >= LINK_READY &&
      carplay_live >= LIVE_NO && carplay_live != LIVE_PAUSED;
}

/* Publication stops immediately on detach. Keeping a pool across an
 * unplug additionally requires proof of Idle, an intact pool, and an
 * individual completion for *every* submission (including the output
 * queue). A driver that omits these callbacks follows normal teardown. */
static int reusable(void)
{
  if (at_state != STATE_IDLE || !park_intent() || pinned || broken || uncertain ||
      !fed || !ready_told || !native_frame(now.cw, now.ch)) return 0;
  int good = 1;
  lock_in(&lk);
  if (callback_fault || reading || taking || reader || picture_mode || active != dec || !cookie) good = 0;
  for (int i = 0; i < MOST; ++i) if (pending_in[i] || pending_out[i]) good = 0;
  lock_out(&lk);
  if (!good) return 0;
  u32 total = 0;
  for (int p = 0; p < 2; ++p) for (u32 i = 0; i < port[p][4]; ++i) {
    omx_buffer *b = (p ? out_all : in_all)[i];
    if (!b || !b->data || !b->room || b->room > POOL_LIMIT-total) return 0;
    total += b->room;
  }
  return 1;
}

static int shut(int allow_park)
{
  if (!dec) return collect_late(0);
  parked = 0;
  draining();
  LOG("[video] closing the decoder, %u pictures were given to it, %u kB", fed, fed_bytes >> 10);
  /* Stop new leases before draining the buffer already owned by the picture
   * thread. Never release OMX memory under a stalled reader or driver. */
  lock_in(&lk);
  int leased = reading;
  watch_output = 0;
  picture_mode = 0; frame_session = 0; video_queued_at = 0; newest = -1; latest = 0;
  lock_out(&lk);
  u32 start = GetTickCount();
  while ((taking || reading) && GetTickCount() - start < 1000) Sleep(1);
  if (reading && !taking && !screen_failed() && !quitting) {
    /* The feed thread has already stopped publication. Keep the CarPlay
     * thread responsive but do not enter Idle, recycle or replace this
     * component until the rendering thread relinquishes its actual lease.
     * After the UI deadline quarantine the lease on this same worker.
     * No further OMX calls until a positive return. Quit and permanent
     * ownership failures still take the conservative shutdown path. */
    allow_park = 0;
    LOG("[video] waiting for late picture reader");
    while (reading && !quitting && !screen_failed()) {
      draining();
      WaitForSingleObject(state_event, screen_timed_out() ? 200 : 50);
    }
    if (!reading) LOG("[video] late picture reader released after %u ms", GetTickCount() - start);
  }
  int held = reading, copying = taking;
  if (held || copying) {
    /* The display watchdog can fail before video_stop. A later completion
     * can still retire the lease, but can no longer restart this session. */
    expired_reader = held && !copying && !quitting;
    LOGE("[video] timed out waiting for picture reader");
    return -1;
  }
  if (leased && !screen_direct()) allow_park = 0;
  if (uncertain) return -1;
  if (at_state != STATE_RUN && at_state != STATE_IDLE && at_state != STATE_LOADED) return -1;
  draining();
  int running = at_state == STATE_RUN;
  if (running && (go_to(STATE_IDLE, "idle") || !reached(STATE_IDLE, "idle", 1))) return -1;
  if (allow_park && running && reusable()) {
    parked = 1; parked_at = GetTickCount(); drain_progress = 0;
    LOG("[video] parked idle decoder %u for at most %u ms", cookie, PARK_MS);
    return 0;
  }
  /* Callbacks no longer inspect the header arrays once teardown is
   * committed. The driver and release lane may invalidate them inline. */
  lock_in(&lk); track_buffers = 0; lock_out(&lk);
  draining();
  int idle = at_state == STATE_IDLE;
  if (idle && go_to(STATE_LOADED, "loaded")) return -1;
  int rc = release_pool(idle);
  if (rc) return rc > 0 ? 0 : -1;
  if (!reached(STATE_LOADED, "loaded", 1)) return -1;
  lock_in(&lk); active = 0; cookie = 0; lock_out(&lk);
  if (release_handle(dec)) return -1;
  dec = 0;
  drain_progress = 0;
  return collect_late(0);
}

#define TRY(what, call) do { int e_ = (call); LOGD("[video] " what ": %x", e_); if (e_) { LOGE("[video] " what " failed: %x", e_); return 0; } } while (0)

static int run_decoder(int resumed);
static _Atomic int default_pool;

static int open_component(int w, int h, int *expanded)
{
  u32 init[4] = { 16, 0 }, unit[4] = { 16, 0 };
  if (!lib.dll) {
    if (!(lib.dll = dll_load("libomxr_core.dll"))) return 0;
    lib.init = dll_function(lib.dll, "OMX_Init"); lib.deinit = dll_function(lib.dll, "OMX_Deinit");
    lib.get = dll_function(lib.dll, "OMX_GetHandle"); lib.release = dll_function(lib.dll, "OMX_FreeHandle"); lib.log_mode = dll_function(lib.dll, "OMXR_SetLogMode");
    if (!lib.init || !lib.get || !lib.release) { lib.dll = 0; return 0; }
  }
  /* Bound the recovery attempt even if the provider blocks on a fresh
   * open. Never deinitialize a library while it owns a pinned handle. */
  if (pinned) draining();
  if (!pinned && lib.log_mode) lib.log_mode(0);
  broken = 0; at_state = STATE_LOADED;
  lock_in(&lk); retire_in = retire_out = in_put = in_got = out_put = out_got = 0; lock_out(&lk); fed = fed_bytes = ready_told = 0;
  if (!pinned) { TRY("OMX_Init", lib.init()); }
  do { ++serial; } while (!serial || (pinned && serial == batch.id));
  if (lib.get(&dec, "OMX.RENESAS.VIDEO.DECODER.H264", (void *)serial, (void *)callbacks) || !dec) {
    if (pinned) { LOGE("[video] independent decoder denied"); refuse_open = dec ? 1 : 2; }
    dec = 0;
    if (!pinned && lib.deinit) lib.deinit();
    return 0;
  }
  if (pinned && dec == batch.owner) {
    LOGE("[video] refused alias of isolated handle");
    dec = 0; refuse_open = 1;
    return 0;
  }
  if (pinned) draining();
  lock_in(&lk);
  memset(pending_in, 0, sizeof pending_in); memset(pending_out, 0, sizeof pending_out);
  active = dec; cookie = serial; callback_fault = 0;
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
    /* Ask for two extra slots only when they are missing. If declined
     * keep the original pool and fall back to the established upload path. */
    if (i && !default_pool && !pinned && screen_direct() && p[5] <= MOST - 2 && p[4] < p[5] + 2) {
      u32 saved[PORT_WORDS];
      memcpy(saved, p, sizeof saved);
      p[4] = p[5] + 2;
      if (!dec->set(dec, P_PORT, p)) { *expanded = 1; continue; }
      memcpy(p, saved, sizeof saved);
      default_pool = 1;
      LOG("[video] extra slots declined, retry default decoder pool");
    }
    TRY("port settings wanted", dec->set(dec, P_PORT, p));
  }
  u32 f[7] = { 0x1C, 0, first_port + 1, 0, 0, NV12, 0 };
  int e = dec->set(dec, P_FORMAT, f);
  LOGD("[video] output colour NV12: %x", e);
  unit[2] = first_port;
  e = dec->get(dec, P_STORE_UNIT, unit);
  if (!e) { unit[3] = 0; e = dec->set(dec, P_STORE_UNIT, unit); }
  LOGD("[video] whole pictures at a time: %x", e);
  lock_in(&lk);
  watch_output = 1; output_notice = suspended_session = 0;
  lock_out(&lk);
  for (u32 i = 0; i < 2; i++) { port[i][0] = 0x60; port[i][2] = first_port + i; TRY("port settings read back", dec->get(dec, P_PORT, port[i])); show_port("now", port[i]); }
  if (port[0][4] > MOST || port[1][4] > MOST || !port[0][4] || !port[1][4]) { LOGE("[video] a number of buffers that cannot be"); return 0; }

  if (port[1][20] != NV12 || !port[0][6] || !port[1][6]) {
    LOGE("[video] incompatible port format or buffer size"); return 0;
  }
  if (pinned) {
    u64 total = (u64)port[0][4]*port[0][6] + (u64)port[1][4]*port[1][6];
    if (total > POOL_LIMIT) { LOGE("[video] replacement pool too large"); return 0; }
  }
  memcpy(raster, port[1], sizeof raster);
  pool_room = ~0u;
  u32 allocated = 0;
  if (go_to(STATE_IDLE, "idle")) return 0;
  for (u32 k = 0; k < 2; k++) for (u32 i = 0; i < port[k][4]; i++) {
    omx_buffer *b = 0;
    int r = dec->allocate(dec, &b, first_port + k, 0, port[k][6]);
    if (r || !b) { uncertain = 1; LOGE("[video] buffer %u of port %u: %x", i, first_port + k, r); return 0; }
    if (pinned && conflicts(b)) {
      LOGE("[video] replacement conflicts with isolated memory");
      uncertain = refuse_open = 1; return 0;
    }
    if (pinned) {
      if (b->room > POOL_LIMIT-allocated) {
        LOGE("[video] actual replacement pool too large");
        uncertain = refuse_open = 1; return 0;
      }
      allocated += b->room;
    }
    if (!i) LOGD("[video] buffers of port %u: header size %x version %x, %u bytes at %x", first_port + k, b->size, b->version, b->room, (u32)b->data);
    (k ? out_all : in_all)[i] = b;
    if (k && b->room < pool_room) pool_room = b->room;
    if (!k) { lock_in(&lk); in_free[in_put++ % MOST] = b; lock_out(&lk); }
  }
  if (!reached(STATE_IDLE, "idle", 0)) return 0;
  return run_decoder(0);
}

static int open_decoder(int w, int h)
{
  int expanded = 0;
  if (open_component(w, h, &expanded)) return 1;
  /* A driver may accept extra output slots but reject that configuration
   * on readback or startup. Never retry a partial allocation, an in-flight
   * state change, or a pool with outstanding ownership. Keep the current
   * SPS/IDR packet for the one fresh open after a confirmed teardown. */
  if (!expanded || !dec || pinned || refuse_open || uncertain) return 0;
  default_pool = 1;
  if (shut(0)) { refuse_open = 1; return 0; }
  if (generation != asked || !wanted || quitting) return 1; /* superseded */
  if (dec || pinned || unavailable || video_failed || screen_failed()) return 0;
  LOG("[video] retry default decoder pool after optional configuration failed");
  return open_component(w, h, &expanded);
}

static int run_decoder(int resumed)
{
  if (resumed) {
    /* Idle returned every header. Discard all queued picture metadata,
     * requeue only empty headers, and issue a new presentation token.
     * The H.264 sender gates this stream on a new native SPS and IDR. */
    parked = 0;
    fed = fed_bytes = ready_told = 0;
    lock_in(&lk);
    retire_in = retire_out = in_put = in_got = out_put = out_got = 0;
    newest = -1; latest = 0; is_fresh = 0; video_queued_at = 0;
    memset(retired, 0, sizeof retired);
    memset(out_full, 0, sizeof out_full);
    for (int p = 0; p < 2; ++p) for (u32 i = 0; i < port[p][4]; ++i) {
      omx_buffer *b = (p ? out_all : in_all)[i];
      b->filled = b->offset = b->ticks = b->time_lo = b->time_hi = b->flags = 0;
      if (!p) in_free[in_put++] = b;
    }
    lock_out(&lk);
  }
  if (go_to(STATE_RUN, "running") || !reached(STATE_RUN, "running", 0)) return 0;
  lock_in(&lk);
  if (resumed && callback_fault) { lock_out(&lk); return 0; }
  int current = generation == asked && wanted;
  if (current) {
    if (!++presentation) ++presentation;
    track_buffers = 1; awaiting_input = resumed;
    watch_output = picture_mode = 1;
    if (output_notice) suspended_session = presentation;
    else frame_session = presentation;
  }
  lock_out(&lk);
  if (!current) return 1;   /* A newer stop owns the drain and its timeout. */
  SetEvent(filled_event);
  for (u32 i = 0; i < port[1][4]; i++) {
    int r = submit_output(out_all[i]);
    if (r) { LOGE("[video] giving output buffer %u: %x", i, r); return 0; }
  }
  if (resumed) LOG("[video] resumed idle decoder %u for presentation %u", cookie, presentation);
  if (pinned) {
    lock_in(&lk);
    current = generation == asked && wanted;
    if (current) drain_progress = 0;
    lock_out(&lk);
    if (current) LOG("[video] independent decoder %u ready", serial);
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
    awaiting_input = 0;
    lock_out(&lk);
    int e = 0, cancelled = 0;
    for (int i = 0; ; i++) {
      /* TRY_LATER does not transfer ownership. Undo the reservation even
       * if a stop or a new generation arrives during the retry delay. */
      if (!wanted || generation != asked) { cancelled = 1; break; }
      e = dec->empty(dec, q);
      if (e != TRY_LATER || i >= 100) break;
      Sleep(5);
    }
    if (cancelled || e) {
      if (!cancelled) LOGE("[video] the decoder does not take %u bytes: %x", n, e);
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
/* Only this thread owns the saved Annex B parameter sets. An internal
 * decoder restart needs them even when they arrived inside the first IDR.
 * Never retain a pointer into a packet after returning it to the queue. */
typedef struct { u8 data[1024]; u32 sps, pps; } parameter_sets;

static int save_settings(parameter_sets *sets, const h264_info *i)
{
  static const u8 start[] = { 0, 0, 0, 1 };
  if (i->sps) {
    if (i->sps_bytes > sizeof sets->data - sizeof start) return 0;
    if (sets->sps != sizeof start + i->sps_bytes ||
        memcmp(sets->data + sizeof start, i->sps, i->sps_bytes)) {
      /* Do not pair a changed SPS with an older PPS. */
      sets->pps = 0;
      sets->sps = sizeof start + i->sps_bytes;
      memcpy(sets->data, start, sizeof start);
      memcpy(sets->data + sizeof start, i->sps, i->sps_bytes);
    }
  }
  if (i->pps && sets->sps) {
    if (i->pps_bytes < 2 || i->pps_bytes + sizeof start > sizeof sets->data - sets->sps) return 0;
    u8 *p = sets->data + sets->sps;
    sets->pps = sizeof start + i->pps_bytes;
    memcpy(p, start, sizeof start);
    memcpy(p + sizeof start, i->pps, i->pps_bytes);
  }
  return 1;
}

static DWORD decoder(void *unused)
{
  static parameter_sets settings;
  packet current = {0};
  int wait_idr = 1, pending_settings = 0;
  int seen = 0, open = 0, bad = 0;
  (void)unused;
  touch_stack(16);
  for (;;) {
    u32 interval = awaiting_release ? 50 : 250;
    if (parked) {
      u32 age = GetTickCount()-parked_at;
      if (age >= PARK_MS) interval = 0;
      else if (PARK_MS-age < interval) interval = PARK_MS-age;
    }
    WaitForSingleObject(work, interval);
    if (unavailable) { CloseHandle(work); return 0; }
    if (awaiting_release && pinned && GetTickCount()-isolated_at >= REPROJECT_GRACE_MS) goto denied;
    if (collect_late(0)) goto stalled;
    if (awaiting_release) {
      if (!pinned) {
        awaiting_release = 0;
        LOG("[video] prior decoder released, ready for fresh projection");
      } else if (batch.done && batch.error) goto denied;
    }
    if (parked && (!park_intent() || GetTickCount()-parked_at >= PARK_MS) && shut(0)) goto stalled;
    if (seen != asked) {
      seen = asked;
      /* A new start can arrive before its first packet. Retain the idle
       * handle only until the original deadline; never renew on stop. */
      if (!(parked && wanted) && shut(!wanted && can_park)) goto stalled;
      settings.sps = settings.pps = 0; wait_idr = 1; pending_settings = 0;
      open = 0; bad = 0;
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
      if (seen == asked) drain_progress = 0;
      stopped = seen;
      lock_out(&lk);
    }
    while (!awaiting_release && wanted && seen == asked) {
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
        lock_in(&lk);
        int same = want.w == now.w && want.h == now.h && want.cw == now.cw &&
                   want.ch == now.ch && want.x == now.x && want.y == now.y;
        now = want;
        lock_out(&lk);
        if (parked && (!same || GetTickCount()-parked_at >= PARK_MS || !reusable()) && shut(0)) goto stalled;
        if (collect_late(RETURN_GRACE_MS)) goto stalled;
        if (seen != asked || !wanted) break;
        open = (parked ? run_decoder(1) : open_decoder(now.w, now.h)) ? 1 : -1;
        if (refuse_open == 2) {
          /* No replacement was granted. Allow a slow, still outstanding
           * original return to finish. Only a real handle release permits
           * one normal open. A duplicate handle is never eligible here. */
          if (collect_late(DENIED_GRACE_MS)) goto stalled;
          refuse_open = 0;
          if (pinned) {
            if ((batch.done && batch.error) || GetTickCount()-isolated_at >= REPROJECT_GRACE_MS) goto denied;
            /* A delayed return may outlast the input queue. Retire the
             * entire projection instead of decoding a backlog. Existing
             * retry policy owns the only allowed restart; new starts stay
             * gated until Loaded and the original FreeHandle succeed. */
            lock_in(&lk);
            awaiting_release = 1; open = -1; slot_out = slot_in;
            if (generation == asked && wanted) video_failed = 1;
            lock_out(&lk);
            LOG("[video] waiting for original return before fresh projection");
            break;
          }
          if (seen != asked || !wanted || quitting) break;
          open = open_decoder(now.w, now.h) ? 1 : -1;
        }
        if (refuse_open) goto stalled;
        if (open < 0) { LOGE("[video] there will be no picture"); video_failed = 1; if (shut(0)) goto stalled; }
      }
      if (seen != asked || !wanted) break;
      u32 prepend = 0, skip = 0;
      if (current.prefix) {
        /* The receiver already located the slices. Never rescan their
         * payload or cache a standalone AUD or SEI as decoder settings. */
        h264_info info;
        h264_look(&info, current.p, current.prefix);
        if (!save_settings(&settings, &info)) {
          LOGE("[video] invalid or oversized parameter sets");
          video_failed = 1;
          break;
        }
        if (info.sps || info.pps) pending_settings = 1;
        if (current.prefix == current.n) continue;
        if (wait_idr || pending_settings) {
          /* Keep a complete in-band pair intact. Supply a missing SPS
           * before an in-band PPS, or a full pair before bare slices. */
          if (!info.sps) prepend = settings.sps + (info.pps ? 0 : settings.pps);
          else if (!info.pps && settings.pps) {
            prepend = settings.sps + settings.pps;
            skip = current.prefix;
          }
        }
      } else if (wait_idr || pending_settings) prepend = settings.sps + settings.pps;
      /* A replacement handle has no reference pictures. Continue reading
       * configuration while the existing stream timeout watches for an IDR. */
      if (wait_idr && (!current.idr || !settings.sps || !settings.pps)) continue;
      if (open > 0) {
        if (fed < 3 || current.n > 200000) { char h[80]; LOGD("[video] picture %u, %u bytes, time %u: %s", fed, current.n, current.ts, hex_text(h, sizeof h, current.p, current.n, 16)); }
        if (give(settings.data, prepend, current.p + skip, current.n - skip, current.ts)) {
          wait_idr = pending_settings = bad = 0;
        } else bad++;
        if (seen != asked || !wanted) break;
        if (bad > 3 || broken > 20) {
          LOGE("[video] the decoder is started anew");
          if (shut(0)) goto stalled;
          open = 0; bad = 0; wait_idr = 1;
        }
      }
    }
  }
denied:
  /* Even after the reconnect deadline, collect a late completion once.
   * Leave playback disabled. Never run a retry loop against the driver. */
  unavailable = video_failed = 1;
  for (;;) {
    int done = batch.done;
    if (done && (batch.error || collected_loaded)) break;
    WaitForSingleObject(done ? state_event : batch.complete, 0xffffffffu);
  }
  collect_late(0);
  return 0;
stalled:
  LOGE("[video] shutdown stalled, retaining leased buffers");
  unavailable = video_failed = 1;
  if (expired_reader) {
    /* After the recovery window, only collect an eventual positive
     * completion. Never request playback or another decoder from here. */
    while (reading && !quitting) WaitForSingleObject(state_event, 0xffffffffu);
    /* Publish the cleanup before checking quit. The exit path either
     * observes an active cleanup or prevents any new calls to OMX. */
    cleaning_reader = 1;
    if (!quitting && !reading && !shut(0) && !dec && !pinned && !uncertain && !awaiting_release) {
      /* The stop is now confirmed. Keep unavailable set: this acknowledges
       * cleanup only, and cannot grant a new playback session. */
      lock_in(&lk);
      if (!wanted && !taking && !reading) { stopped = asked; drain_progress = 0; }
      lock_out(&lk);
      LOG("[video] cleaned up expired picture reader");
    }
    cleaning_reader = 0;
  }
  return 0;
}

/* ---- the thread that takes the pictures ---- */
/* GetParameter can itself call back or block. Only the picture worker
 * calls it here, with taking held across the call and lk released. A new
 * notification, unplug or stop invalidates an unanswered query. */
static void refresh_output(u32 notice)
{
  u32 p[PORT_WORDS] = { 0x60, 0, first_port + 1 };
  int err = dec->get(dec, P_PORT, p);
  u32 row = p[14], rows = p[15] ? p[15] : p[13];
  u32 w = (u32)now.cw, h = (u32)now.ch, x = (u32)now.x, y = (u32)now.y;
  int safe = !err && p[2] == first_port + 1 && p[20] == NV12 && p[19] == port[1][19] &&
      p[4] == port[1][4] && p[5] <= p[4] && p[6] && p[6] <= pool_room &&
      (p[12] == (u32)now.w || (!x && p[12] == w)) &&
      (p[13] == (u32)now.h || (!y && p[13] == h)) &&
      row >= x + w && rows >= y + h && row <= 4096 && rows <= 4096 &&
      !((row | rows) & 1) && row * rows + row * ((y + h) / 2 - 1) + x + w <= pool_room;
  lock_in(&lk);
  if (!picture_mode || generation != asked || !wanted || output_notice != notice) {
    lock_out(&lk); return;
  }
  output_notice = 0;
  int changed = !safe || p[12] != raster[12] || p[13] != raster[13] ||
      p[14] != raster[14] || p[15] != raster[15] || p[5] != raster[5];
  if (changed) {
    /* Outgoing readers retain their old lease until video_done. Invalidate
     * queued pictures, late callbacks, still replays and the GL probe. */
    picture_layout++;
    memcpy(old_raster, pending_out, sizeof old_raster);
    replace_latest(0);
    newest = -1; is_fresh = -1; video_queued_at = still_session = 0;
    if (!++presentation) ++presentation;
    suspended_session = presentation;
  }
  if (safe) {
    memcpy(raster, p, sizeof raster);
    frame_session = suspended_session;
  } else {
    watch_output = picture_mode = 0;
    video_failed = 1;
  }
  lock_out(&lk);
  if (!err) show_port(changed ? "updated" : "unchanged", p);
  if (!safe) LOGE("[video] incompatible output change, readback %x, pool room %u", err, pool_room);
}

static int keep(omx_buffer *b, u32 layout)
{
  const u32 *p = raster;
  u32 row = p[14], rows = p[15] ? p[15] : p[13], w = (u32)now.cw, h = (u32)now.ch, t = GetTickCount(), need;
  static u32 slow, most, sum, count;
  int to;
  if (!row) row = (u32)((now.w + 31) & ~31);
  u32 x = (u32)now.x, y0 = (u32)now.y;
  if (!b->data || b->offset > b->room || !w || !h || w > FULL_W || h > FULL_H ||
      ((x | y0 | w | h) & 1) || row > 4096 || rows > 4096 || row < w || rows < h ||
      x > row - w || y0 > rows - h || b->filled > b->room - b->offset ||
      row * rows + row * ((y0 + h) / 2 - 1) + x + w > b->filled) {
    LOGE("[video] short or invalid NV12 picture: filled=%u room=%u", b->filled, b->room); return 0;
  }
  /* The direct path is limited to the native, aligned layout. Do not
   * starve OMX when a driver has not allocated two spare buffers. */
  if (!default_pool && screen_direct() && w == FULL_W && !x && !y0 && !b->offset && !((u32)b->data & 15) &&
      row == 768 && p[14] == row && rows == p[15] && rows <= 864 && !(rows & 1) &&
      b->filled >= row * rows * 3 / 2 && p[4] >= 2 && p[5] <= p[4] - 2) {
    lock_in(&lk);
    if (generation != asked || !picture_mode || layout != picture_layout) { lock_out(&lk); return 0; }
    kept_output = taking_output;
    replace_latest(b);
    newest = -1; pic_w = (int)w; pic_h = (int)h; queued(FRESH_OUTPUT);
    video_pictures++;
    lock_out(&lk);
    return 1;
  }
  need = FULL_W * FULL_H * 3 / 2;
  if (!picture_room) {
    for (int i = 0; i < CPU_PICTURES; i++) if (!picture[i] && !(picture[i] = ihu_alloc(need))) {
      LOGE("[video] no memory for pictures"); video_failed = 1; return 0;
    }
    picture_room = need;
  }
  lock_in(&lk);
  for (to = 0; to == newest || to == showing; to++) ;
  lock_out(&lk);
  const u8 *y = b->data + b->offset + row * (u32)now.y + (u32)now.x, *uv = b->data + b->offset + row * rows + row * (u32)(now.y / 2) + (u32)now.x;
  u8 *o = picture[to];
  /* Contiguous NV12 may still have vertical padding between planes.
   * Retain row-wise cropping on the usual padded 768-byte layout. */
  if (row == w) {
    if (uv == y + w*h) copy_fast(o, y, w*h*3/2);
    else { copy_fast(o, y, w*h); copy_fast(o + w*h, uv, w*h/2); }
  } else {
    for (u32 i = 0; i < h; i++, y += row, o += w) copy_fast(o, y, w);
    for (u32 i = 0; i < h / 2; i++, uv += row, o += w) copy_fast(o, uv, w);
  }
  lock_in(&lk);
  /* The UI can change layouts during a CPU copy. Only publish a frame
   * received for the layout which still owns the surface. */
  if (generation != asked || !picture_mode || layout != picture_layout) { lock_out(&lk); return 0; }
  kept_output = taking_output;
  replace_latest(0);
  pic_w = (int)w; pic_h = (int)h; newest = to; queued(FRESH_OUTPUT);
  video_pictures++;
  lock_out(&lk);
  t = GetTickCount() - t;
  if (t > most) most = t;
  sum += t;
  if (t > 15) slow++;
  if (++count == 300) { LOGD("[video] taking a picture over: %u ms on average, %u at most, %u of 300 over 15 ms", sum / 300, most, slow); count = sum = most = slow = 0; }
  return 0;
}

static DWORD taker(void *unused)
{
  (void)unused;
  touch_stack(8);
  for (;;) {
    WaitForSingleObject(filled_event, 250);
    for (;;) {
      omx_buffer *b = 0;
      int recycle = 0;
      u32 layout = 0, notice = 0;
      lock_in(&lk);
      if (picture_mode && generation == asked && wanted) {
        if (output_notice) notice = output_notice;
        else if (retire_in != retire_out) { b = retired[retire_out++ % MOST]; recycle = 1; }
        else if (out_got != out_put) {
          layout = out_layout[out_got % MOST];
          b = out_full[out_got++ % MOST];
          taking_output = out_got;
          recycle = layout != picture_layout;
        }
        if (b || notice) taking = 1;
      }
      lock_out(&lk);
      if (notice) {
        refresh_output(notice);
        taking = 0;
        continue;
      }
      if (!b) break;
      if (!recycle && b->filled) {
        if (!ready_told) { ready_told = 1; LOG("[video] first picture: %u bytes", b->filled); }
        broken = 0;                                    /* it copes */
        if (keep(b, layout)) { taking = 0; continue; }
      } else if (!recycle) LOGD("[video] an empty buffer has come out, flags %x", b->flags);
      b->filled = 0; b->offset = 0; b->flags = 0;
      int e = submit_output(b);
      if (e) { LOGE("[video] giving an output buffer back: %x", e); video_failed = 1; }
      taking = 0;
    }
  }
  return 0;
}

const u8 *video_take(const u8 **uv, int *w, int *h, int *fresh, u32 *session, int *stride, int *rows)
{
  const u8 *r = 0;
  if (!initialized) return 0;
  lock_in(&lk);
  /* An unconsumed packet from an earlier surface must not become the
   * next surface's first frame. keep() clears this mark on publication. */
  if (is_fresh < 0) { lock_out(&lk); return 0; }
  int output = is_fresh == FRESH_OUTPUT;
  if (latest && frame_session && !reading) {
    reader = latest; reading = 1;
    *session = frame_session; *fresh = is_fresh; is_fresh = 0;
    *w = pic_w; *h = pic_h; *stride = (int)raster[14]; *rows = (int)raster[15];
    r = reader->data; *uv = r + *stride * *rows;
  } else if (newest >= 0 && frame_session) {
    *session = frame_session; *fresh = is_fresh || showing != newest;
    is_fresh = 0; showing = newest;
    r = picture[newest]; *w = pic_w; *h = pic_h; *uv = r + pic_w * pic_h;
  }
  if (r) video_queued_at = 0;
  /* A repaint of a previously acknowledged output is not a new decode.
   * Preserve its original acknowledgement through repeated invalidations. */
  if (r && output) {
    extern _Atomic unsigned screen_drawn;
    still_session = frame_session;
    take_baseline = screen_drawn;
  }
  lock_out(&lk);
  return r;
}

void video_layout_changed(int leaving)
{
  static u32 previous_session;
  if (!initialized) return;
  lock_in(&lk);
  if (leaving) previous_session = frame_session;
  if (previous_session && previous_session == frame_session) {
    /* Invalidate queued, in-progress and already published pictures.
     * The first opening of a new session has no previous surface. */
    if (is_fresh == FRESH_OUTPUT) still_session = 0;  /* never rescue an unseen output */
    picture_layout++;
    is_fresh = -1; video_queued_at = 0;
  }
  /* Do not detach a reader or alter showing. A draw already in progress
   * still owns its storage until it returns. A new session starts clean. */
  lock_out(&lk);
}

void video_done(void)
{
  lock_in(&lk);
  int send = picture_mode && reader && reader != latest;
  int wake = reading && !picture_mode;
  if (send) retired[retire_in++ % MOST] = reader;
  reader = 0; reading = 0;
  lock_out(&lk);
  if (send) SetEvent(filled_event);
  if (wake) SetEvent(state_event);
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
  if (!make_lane()) LOG("[video] no return worker; use conservative synchronous teardown");
  initialized = 1;
}

/* This runs on the session worker only after a quiet, authorized
 * transition. No new decode, copied pixels or outstanding reader. The
 * renderer must acquire the retained frame and confirm a new draw. */
int video_repaint_still(void)
{
  if (!initialized) return 0;
  lock_in(&lk);
  int eligible = is_fresh < 0 && still_session && video_current(still_session) &&
                 wanted && picture_mode && generation == asked && !reading && !taking &&
                 kept_output == last_output && out_got == out_put &&
                 (latest || newest >= 0) && take_baseline != screen_drawn;
  if (eligible) {
    queued(REVALIDATED_STILL);
    video_repaints++;
  }
  lock_out(&lk);
  return eligible;
}

void video_start(int w, int h, int x, int y, int cw, int ch)
{
  threads();
  if (!initialized || unavailable || awaiting_release) { video_failed = 1; return; }
  lock_in(&lk);
  want.w = w; want.h = h; want.x = x; want.y = y; want.cw = cw; want.ch = ch;
  frame_session = 0; video_queued_at = 0; newest = -1; latest = 0; slot_out = slot_in; slots_full = 0; video_failed = 0; wanted = 1; asked++;
  lock_out(&lk);
  SetEvent(work);
}

void video_stop(void)
{
  if (!initialized) return;
  lock_in(&lk);
  /* Covers a feed call which has not returned to the worker loop yet.
   * Additional stop requests must not keep moving its deadline. */
  if (!drain_progress) draining();
  can_park = carplay_link == LINK_READY && carplay_live == LIVE_NO && park_intent();
  frame_session = 0; video_queued_at = 0; newest = -1; latest = 0; wanted = 0; slot_out = slot_in; asked++;
  lock_out(&lk);
  SetEvent(work);
}


/* Poll from the CarPlay worker. A stalled driver must never block the UI
 * thread or trigger another session on top of unreleased resources. */
int video_blocked(void)
{
  if (unavailable) return 1;
  u32 tick = drain_progress;
  return tick && GetTickCount() - tick >= DRAIN_STUCK_MS && drain_progress == tick;
}
int video_drained(void) { return !wanted && stopped == asked && !unavailable; }
int video_prepare(void)
{
  if (!video_drained() || awaiting_release) return 0;
  video_failed = 0;
  return 1;
}

void video_wait_stopped(void)
{
  if (!initialized) return;
  quitting = 1;
  /* An already stopped stream may still own an idle pool. Ask the same
   * decoder thread to release it rather than racing it from this thread. */
  if (!unavailable) video_stop();
  else SetEvent(state_event);
  u32 t = GetTickCount();
  while ((cleaning_reader || (!unavailable &&
         (stopped != asked || (pinned && (!batch.done || !batch.error))))) &&
         GetTickCount() - t < 2500) Sleep(5);
  if (stopped != asked) LOGE("[video] shutdown not confirmed");
  if (pinned) LOG("[video] exit with isolated decoder; resources unconfirmed");
}
