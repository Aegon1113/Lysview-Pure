/* Upstream: https://github.com/Lystic317/lysviewv2.0/blob/3d4481ffd7759bb0c4a5098dffde387fb5875c3f/view/carplay.c
 * Lysview Pure, modified 2026-12-30: Preserve the foreground cable wait until first presentation.
 * See SOURCES.md and NOTICE.txt for authors and licenses.
 */
/* carplay.c - the phone's CarPlay picture in full view, from the unit's own programs.
 *
 * The unit's DiPO.exe talks to the iPhone. It tells the phone how large the picture may be, puts the H.264 it gets into shared memory
 * (the "ring"), from where the unit's player takes it, and hands touches on. The menu tells it with one call what is on the screen.
 * So nothing of that is done again here. This
 *   1. writes a larger picture size (the unit has 748 x 480) to where DiPO.exe takes it from when an iPhone connects,
 *   2. makes the menu's call "CarPlay is on the screen" while Lysview is in full view, so that the phone sends its picture,
 *   3. reads along in the ring, gives the pictures to a decoder of our own (video.c), and keeps large ones from the unit's player, and
 *   4. tells DiPO.exe where the picture is, and which finger is meant for it.
 * Everything is in memory: when the unit restarts, it is as it was. No file or setting of the unit is changed.
 *
 * All places and names below were read out of the programs of an IHU 3.2. Before anything is written, the code of the running DiPO.exe
 * is compared with those by a checksum; with any other, this does nothing. */
#include "unit.h"
#include "h264.h"

_Atomic int carplay_link, carplay_size, carplay_live, carplay_w, carplay_h, carplay_refresh;
static _Atomic int carplay_x, carplay_y, area_w, area_h; /* confirmed HMI viewport */
static _Atomic int from_full, camera_return, grant_retry;
static _Atomic int wanted, full, new_size, presses, ending, armed;      /* from the page. ending 1: the app is being closed, 2: all is put back */
enum { RETRY_HANDOFF = 1, RETRY_ENTRY = 2, RETRY_ATTACHED = 3 };
/* A projection request is not a new USB or CarPlay negotiation. Some
 * receivers can update a live source, others latch it for the entire link. */
enum { WIRE_IDLE, WIRE_WATCH, WIRE_RELEASE, WIRE_REQUEST, WIRE_FRAMES, WIRE_ORIGINAL_KEY };
enum { SHORT_SOURCE = (FULL_W << 16) | 480, WIRE_WATCH_MS = 7000,
       WIRE_RELEASE_MS = 2500, WIRE_FRAMES_MS = 5000 };
static _Atomic u32 released_at, return_delay, grant_at;
/* Layout events and the camera notification use different queues. A
 * recently presented full view may qualify for one camera handback.
 * Neither a timestamp nor the window dimensions confer permission. */
static _Atomic u32 departed_at, camera_request_at, full_history;
/* The request deadline ends at the paired grant. An authorized return
 * remains interruptible while this same link waits for its first picture,
 * including a decoder retry or a stream already in progress. It never
 * authorizes a layout request by itself. */
enum { RETURN_NONE, RETURN_PAUSED, RETURN_READY, RETURN_STARTING, RETURN_IN_PLACE };
static int starting_camera(int phase)
{
  return phase == RETURN_STARTING || phase == RETURN_IN_PLACE;
}
static void finish_camera_start(void)
{
  int expected = camera_return;
  if (!starting_camera(expected)) return;
  __c11_atomic_compare_exchange_strong(&camera_return, &expected, RETURN_NONE,
                                       __ATOMIC_SEQ_CST, __ATOMIC_SEQ_CST);
}
enum { RETURN_WAIT_MS = 200, FACTORY_WAIT_MS = 800, RETURN_WINDOW_MS = 3000, STREAM_GRACE_MS = 650 };
enum { CAMERA_SKEW_MS = 600, CAMERA_HIDDEN_MS = 6500 };
static int recent(u32 now, u32 since, u32 window)
{
  return since && now - since < window;
}
static _Atomic int surface;
static _Atomic u32 source_shape;
static u32 mismatch_since;
static int mismatch;
enum { NATIVE_WAIT_MS = 1600, STALE_MS = 6000, RECONNECT_SETTLE_MS = 600 };
/* Only the worker owns teardown. A UI request is consumed once, in the
 * same projection, after checking the current vehicle priority again. */
static _Atomic unsigned reconnect_request, projection_id, clear_at, entry_at;
/* An explicit foreground start can span a short-source rejection and
 * a physical reattachment. This latch ends at the first picture, a real
 * interruption, cancellation or loss of the foreground surface. It is
 * never set by a camera return or by a background reconnect. */
static _Atomic int media_entry, opening_attach;
static int starting_on_media(void)
{
  u32 stamp = entry_at;
  return !clear_at && stamp && GetTickCount() - stamp < 250;
}
int carplay_priority_clear(void)
{
  u32 stamp = clear_at;
  return stamp && GetTickCount() - stamp < 250 && carplay_link > 0 &&
         carplay_live != LIVE_PAUSED;
}
/* An explicit foreground launch may start on the ordinary media page.
 * Keep automatic returns on the narrower priority_clear() policy. */
int carplay_entry_clear(void)
{
  u32 stamp = entry_at;
  return stamp && GetTickCount() - stamp < 250 && carplay_link > 0 &&
         carplay_live == LIVE_NO && !ending && !screen_failed() && !video_blocked();
}
unsigned carplay_source(void) { return source_shape; }
static int native_source(void)
{
  return source_shape == ((FULL_W << 16) | FULL_H) && native_frame(carplay_w, carplay_h);
}
static _Atomic u32 moving_since, touch_epoch;

/* ---- DiPO.exe's memory. It is always loaded at 0x10000 ---- */
enum { CODE = 0x1E000, CODE_BYTES = 0x1A000 };         /* the functions that were read */
#define CODE_SUM 0x4971FD1Fu
enum {
  STATUS = 0xC2ADC,                                    /* what the menu last said is on the screen, see SAID_ */
  CLIENT = 0xD038C,                                    /* -> +0x3C -> the settings, +0x60: width, height, both in mm, features, pictures a second.
                                                        * -> +0x2C -> what each iPhone is told, +0x10: pictures a second, ?, width, height, both in mm */
  SESSION = 0xD0390,                                   /* 3, 4: an iPhone is connected with CarPlay */
  ASK_KIND = 0xD0398,                                  /* what to open on the phone; 0: what was open last */
  SCREEN = 0xD03A8,                                    /* -> +0x1C: whose the screen is, see OWNER_ */
  INPUT = 0xD03AC,                                     /* -> +8: the touch thread; +0xC: x, y, w, h of the picture; +0x38: touches are wanted */
  ASK = 0xD03B9, ASK_NOT = 0xD03BC, STREAM = 0xD03ED   /* bytes: ask the phone for its screen; but do not; a picture stream runs */
};
enum { SAID_CAMERA, SAID_CALL, SAID_MEDIA, SAID_CARPLAY, SAID_OFF, SAID_POPUP, SAID_OTHER };
enum { OWNER_CAR = 0, OWNER_PHONE = 3 };               /* 1, 2: lent to the car; 4: the phone's for a while */

/* Treat an unreadable status (zero) and unknown HUD states as priority UI. */
static int priority_ui(u32 v) { return v != SAID_MEDIA && v != SAID_OTHER && v != SAID_CARPLAY; }
/* Owner 1 or 2 can precede a call/camera status. Unknown owners fail closed. */
static int loaned(u32 owner) { return owner == 1 || owner == 2 || owner > 4; }
static HANDLE dipo;
static u32 dipo_id;
static HANDLE (*open_process)(DWORD, BOOL, DWORD);
static BOOL (*read_memory)(HANDLE, const void *, void *, DWORD, DWORD *), (*write_memory)(HANDLE, void *, const void *, DWORD, DWORD *);

static int peek(u32 at, void *to, u32 n)
{
  DWORD got = 0;
  return read_memory(dipo, (const void *)at, to, n, &got) && got == n;
}
static u32 word(u32 at) { u32 v = 0; return peek(at, &v, 4) ? v : 0; }
static int available_now(void)
{
  u32 screen, owner;
  if (!peek(SCREEN, &screen, 4) || !screen || !peek(screen + 0x1C, &owner, 4)) return 0;
  /* A media selection may arrive between the worker poll and the
   * pending foreground transition. Apply the same veto on each recheck. */
  u32 status = word(STATUS);
  return !loaned(owner) && !priority_ui(status) &&
         (status != SAID_MEDIA || media_entry || !wanted);
}
static int poke(u32 at, const void *from, u32 n)
{
  DWORD put = 0;
  if (write_memory(dipo, (void *)at, from, n, &put) && put == n) return 1;
  LOGE("[car] writing %u bytes at %x failed, error %u", n, at, GetLastError());
  return 0;
}
static int poke_word(u32 at, u32 v) { return poke(at, &v, 4); }

typedef struct { DWORD size, usage, id, heap, module, threads, parent; LONG priority; DWORD flags; wchar_t exe[260]; DWORD base, key; } process_entry;

/* which programs run: gives DiPO.exe's number, and tells the log who has come and gone */
static int listed_ok;
static u32 programs(void)
{
  static HANDLE (*snapshot)(DWORD, DWORD);
  static BOOL (*done)(HANDLE), (*first)(HANDLE, void *), (*next)(HANDLE, void *);
  static process_entry p;
  static struct { u32 id; int there; wchar_t exe[32]; } have[96];
  static int n, before;
  static const wchar_t name[] = L"dipo.exe";
  u32 id = 0;
  int i;
  listed_ok = 0;
  if (!snapshot) {
    HANDLE t = dll_load("toolhelp.dll"), core = dll_load("coredll.dll");
    open_process = dll_function(core, "OpenProcess"); read_memory = dll_function(core, "ReadProcessMemory"); write_memory = dll_function(core, "WriteProcessMemory");
    done = dll_function(t, "CloseToolhelp32Snapshot"); first = dll_function(t, "Process32First"); next = dll_function(t, "Process32Next");
    snapshot = dll_function(t, "CreateToolhelp32Snapshot");
  }
  if (!snapshot || !done || !first || !next || !open_process || !read_memory || !write_memory) return 0;
  HANDLE h = snapshot(2 | 0x40000000, 0);              /* programs, without their heaps */
  if (h == INVALID_HANDLE_VALUE) return 0;
  for (i = 0; i < n; i++) have[i].there = 0;
  p.size = sizeof p;
  for (int ok = first(h, &p); ok; ok = next(h, &p)) {
    listed_ok = 1;
    for (i = 0; name[i] && (p.exe[i] | 32) == (name[i] | 32); i++) ;
    if (!name[i] && !p.exe[i]) id = p.id;
    for (i = 0; i < n && have[i].id != p.id; i++) ;
    if (i == 96) continue;
    if (i == n) {
      n++; have[i].id = p.id;
      for (int k = 0; k < 32; k++) if (!(have[i].exe[k] = k < 31 ? p.exe[k] : 0)) break;
      if (before) LOG("[unit] %S has started", have[i].exe);
    }
    have[i].there = 1;
  }
  done(h);
  for (i = 0; i < n; ) if (have[i].there) i++; else { LOG("[unit] %S has ended", have[i].exe); have[i] = have[--n]; }
  before = 1;
  return id;
}

static int known(void)
{
  static u32 part[1024];
  u32 sum = 0x811C9DC5u;
  for (u32 at = CODE; at < CODE + CODE_BYTES; at += sizeof part) {
    if (!peek(at, part, sizeof part)) { LOGE("[car] DiPO.exe cannot be read at %x, error %u", at, GetLastError()); return LINK_CLOSED; }
    for (int i = 0; i < 1024; i++) sum = (sum ^ part[i]) * 0x01000193u;
  }
  if (sum == CODE_SUM) return LINK_READY;
  LOGE("[car] this DiPO.exe is another one: %x. Nothing is changed", sum);
  return LINK_OTHER;
}

/* ---- the call that the menu makes. The menu's programs call each other through shared memory: a number of the function and its
 * arguments go into the callee's queue, and two events are set: one for a callee that is in a call already, one that wakes it. After the
 * answer it waits, without a limit, for the first event once more, and does nothing else until then: no iPhone, no touches, no menu.
 * Shared memory of theirs has its size in front, 4 bytes. ---- */
typedef struct { u32 bytes, room, put, got, state, data[4]; } queue;
enum { QUEUE_ROOM = 0x10400, FREE = 0, CALLED = 1, DONE = 4 };      /* 2: it runs, 3: its answer did not fit */
static volatile queue *calls;
static HANDLE calls_lock, calls_event, calls_wake;

static void *shared(const wchar_t *name)               /* only if it is there already */
{
  HANDLE h = CreateFileMappingW(INVALID_HANDLE_VALUE, 0, PAGE_READWRITE, 0, 0x100, name);
  if (h && GetLastError() != 183) { CloseHandle(h); h = 0; }
  void *p = h ? MapViewOfFile(h, 2, 0, 0, 0) : 0;
  if (h) CloseHandle(h);
  if (!p) LOGE("[car] there is no shared memory %S", name);
  return p;
}

static void close_calls(void)
{
  if (calls) UnmapViewOfFile((void *)calls);
  if (calls_wake) CloseHandle(calls_wake);
  if (calls_lock) CloseHandle(calls_lock);
  if (calls_event) CloseHandle(calls_event);
  calls = 0; calls_wake = calls_lock = calls_event = 0;
}

static int find_calls(void)
{
  close_calls();
  static wchar_t w[80];
  const u8 *list = shared(L"UI_FUNCDB_SHAREDINFO_MEMORY");
  if (!list) return 0;
  list += 4;
  int n = *(const int *)(list + 0x80), i, mine = -1;
  for (i = 0; i < n && i < 40; i++) {
    u32 id = *(const u32 *)(list + 0x2888 + 4 * i);
    if (id == dipo_id) mine = i;
  }
  if (mine >= 0) {
    const wchar_t *wake = (const wchar_t *)(list + 0x1488 + 128 * mine);
    LOG("[car] called as %d: %S, woken by %S", mine, (const wchar_t *)(list + 0x88 + 128 * mine), wake);
    calls_wake = CreateEventW(0, 0, 0, wake);
  }
  UnmapViewOfFile(list - 4);
  if (mine < 0) { LOGE("[car] DiPO.exe is not among the %d programs that can be called", n); return 0; }
  wsprintfW(w, L"UI_FUNCDB_QUEUE_FUNCTION_%02d", mine);
  volatile queue *q = shared(w);
  if (!q) return 0;
  if (q->room != QUEUE_ROOM) { LOGE("[car] its queue has another form: %x %x", q->bytes, q->room); UnmapViewOfFile((void *)q); return 0; }
  wsprintfW(w, L"UI_FUNCDB_QUEUE_SYNC_FUNCTION_%02d", mine);
  calls_lock = CreateMutexW(0, 0, w);
  wsprintfW(w, L"UI_FUNCDB_SERVER_FUNCWAIT_%02d", mine);
  calls_event = CreateEventW(0, 0, 0, w);
  if (!calls_lock || !calls_event || !calls_wake) { UnmapViewOfFile((void *)q); close_calls(); return 0; }
  calls = q;
  return 1;
}

/* function 0: what is on the screen now. The menu fills the queue without its lock, so one that has just changed is left alone. */
static const u8 yes = 1;
static _Atomic u32 first_draw;
static int handoff_pending;
static void check_handoff(void)
{
  if (!handoff_pending && !available_now()) {
    handoff_pending = 1;
    carplay_live = LIVE_PAUSED;
  }
}
static int say(u32 what)
{
  if (!calls && !find_calls()) return 0;
  u32 started = GetTickCount();
  for (int i = 0; i < 100 && GetTickCount() - started < 600; i++) {
    u32 put = calls->put, state = calls->state;
    Sleep(5);
    if (!available_now() || (what == SAID_CARPLAY && (ending || !wanted || !full))) return 0;
    if (state != FREE || calls->state != FREE || calls->put != put) continue;
    DWORD lock_result = WaitForSingleObject(calls_lock, 40);
    if (lock_result && lock_result != 0x80) continue;
    int ours = calls->state == FREE && calls->put == put && available_now() &&
               (what != SAID_CARPLAY || (!ending && wanted && full));
    if (ours) {
      calls->got = 0; calls->data[0] = 0; calls->data[1] = what; calls->put = 8;
      __sync_synchronize();
      calls->state = CALLED;
      SetEvent(calls_event); SetEvent(calls_wake);
    }
    ReleaseMutex(calls_lock);
    if (!ours) continue;
    u32 t = GetTickCount();
    /* Finish the mandatory acknowledgement, but yield the window immediately
     * even if the request has no response or the interruption is short. */
    while (calls->state < 3 && GetTickCount() - t < 2000) {
      check_handoff();
      Sleep(5);
    }
    check_handoff();
    state = calls->state;
    u32 release = GetTickCount();
    do {
      lock_result = WaitForSingleObject(calls_lock, 20);
      check_handoff();
    } while (lock_result == 258 && GetTickCount() - release < 1000);
    if (lock_result && lock_result != 0x80) {
      LOGE("[car] queue release timed out, leaving queue intact");
      SetEvent(calls_event);
      return 0;
    }
    /* Commit the pending phone request only on an accepted call, before
     * releasing the server. On timeout the next OEM menu event must never
     * consume a stale ASK. Do not arm while the car owns the screen. */
    int commit = 1;
    if (state == DONE && what == SAID_CARPLAY) {
      commit = !handoff_pending && !ending && full && wanted && !screen_failed() &&
               available_now() && poke(ASK, &yes, 1);
    }
    calls->state = FREE;
    ReleaseMutex(calls_lock);
    SetEvent(calls_event);
    if (state == DONE) LOG("[car] said that %u is on the screen, done after %u ms", what, GetTickCount() - t);
    else LOGE("[car] said that %u is on the screen, but no answer: %u", what, state);
    return state == DONE && commit && !handoff_pending;
  }
  LOGE("[car] its queue does not get free: %u", calls->state);
  return 0;
}

/* ---- what is going on in DiPO.exe ---- */
static struct { u32 client, settings, told, screen, input, session, status, owner, stream, stream_known; } is;
static int taken;
static u32 said;
static int interrupted(int suspended)
{
  if (priority_ui(is.status) || loaned(is.owner)) return 1;
  /* MEDIA is a screen, not an audio-focus notification. A deliberate start
   * there is OK. Never take it back after a call or after the user leaves us. */
  return is.status == SAID_MEDIA && wanted && (full || taken) &&
         (suspended || !media_entry || (taken && said != SAID_MEDIA));
}
static const u32 unit_size[6] = { 748, 480, 134, 86, 8, 60 }, our_size[6] = { FULL_W, FULL_H, 134, 153, 8, 30 };      /* 748 pixels are 134 mm */


/* The first iPhone after the unit's start is told the size in the settings, which is then noted down for all that follow. From then on the
 * settings only scale touches, so they have to be what the connected iPhone has. */
static int size_in(const u32 *v, int n)                /* 1: ours, 0: the unit's, -1: neither */
{
  return !memcmp(v, our_size, 4u * (u32)n) ? 1 : !memcmp(v, unit_size, 4u * (u32)n) ? 0 : -1;
}
/* The worker is the only writer. Never apply an old snapshot to a new object. */
static struct {
  u32 client, settings, told, original[6], applied[6], next[4], fps;
  int active, settings_dirty, told_dirty;
} saved;
static int refused, unreadable;

static int store_checked(u32 addr, const u32 *data, u32 bytes)
{
  u32 readback[6];
  return bytes <= sizeof readback && poke(addr, data, bytes) &&
         peek(addr, readback, bytes) && !memcmp(data, readback, bytes);
}

static int restore_field(u32 addr, const u32 *value, const u32 *applied, u32 bytes)
{
  u32 v[6];
  if (!peek(addr, v, bytes)) return 0;
  return !memcmp(v, value, bytes) || (!memcmp(v, applied, bytes) && store_checked(addr, value, bytes));
}

static int restore_sizes(void)
{
  if (!saved.active) return 1;
  u32 client = word(CLIENT), settings = 0, told = 0;
  if (!client || client != saved.client || !peek(client + 0x3C, &settings, 4) || !peek(client + 0x2C, &told, 4)) {
    LOGE("[car] could not verify size restoration");
    return 0;
  }
  /* A first connection may have copied our settings since the last poll. */
  if (!saved.told && told && saved.settings_dirty && settings + 0x60 == saved.settings) {
    saved.told = told; saved.told_dirty = 1;
    memcpy(saved.next, saved.original, 16); saved.fps = saved.original[5];
  }
  if (saved.told_dirty && told && told == saved.told) {
    int dims = restore_field(told + 0x18, saved.next, our_size, 16);
    int fps = restore_field(told + 0x10, &saved.fps, our_size + 5, 4);
    if (dims && fps) saved.told_dirty = 0;
  }
  if (saved.settings_dirty && settings && settings + 0x60 == saved.settings &&
      restore_field(saved.settings, saved.original, saved.applied, 24)) saved.settings_dirty = 0;
  if (saved.settings_dirty || saved.told_dirty) {
    LOGE("[car] could not verify size restoration");
    return 0;
  }
  memset(&saved, 0, sizeof saved);
  return 1;
}

static int sizes(void)
{
  u32 v[6], t[4], fps = 0;
  int wish = new_size && full && !ending && !screen_failed();
  if (!is.settings || !peek(is.settings, v, 24)) return saved.active || wish ? -1 : 0;
  int has = size_in(v, 6), next = has;
  if (is.told) {
    if (!peek(is.told + 0x18, t, 16) || !peek(is.told + 0x10, &fps, 4)) return saved.active || wish ? -1 : 0;
    next = size_in(t, 4);
    if (next >= 0 && fps != (next ? our_size[5] : unit_size[5])) next = -1;
  }
  if (has < 0 || next < 0) return saved.active || wish ? -1 : 0;
  if (!priority_ui(is.status) && (wish || saved.active)) {
    if (!saved.active) {
      saved.active = 1; saved.client = is.client; saved.settings = is.settings;
      memcpy(saved.original, v, 24);
    }
    if (saved.client != is.client || saved.settings != is.settings || (saved.told && saved.told != is.told)) return -1;
    if (is.told && !saved.told) {
      saved.told = is.told;
      if (saved.settings_dirty && next == has) {
        memcpy(saved.next, saved.original, 16); saved.fps = saved.original[5]; saved.told_dirty = 1;
      } else {
        memcpy(saved.next, t, 16); saved.fps = fps;
      }
    }
    if (wish) {
      if (is.told && !next) {
        saved.told_dirty = 1;
        if (!store_checked(is.told + 0x18, our_size, 16) ||
            !store_checked(is.told + 0x10, our_size + 5, 4)) return -1;
      }
      if (is.told || is.session <= 1) new_size = 0;
      next = 1;
    }
    int target = (is.session <= 1 || !is.told) ? next : carplay_w != FULL_W ? has :
                 carplay_h == FULL_H ? 1 : carplay_h == (int)unit_size[1] ? 0 : has;
    if (target != has) {
      saved.settings_dirty = 1;
      memcpy(saved.applied, target ? our_size : unit_size, 24);
      if (!store_checked(is.settings, saved.applied, 24)) return -1;
      has = target;
    }
  }
  return has ? next ? 2 : 3 : next ? 1 : 0;
}

/* ---- the unit's player: its decoder is set up for 748 x 480. See guard() ---- */
enum { ALL, FIRST, NONE };                             /* what it gets of the stream: all; to be seen by the first picture; nothing */
static _Atomic int player_gets;
static const volatile u32 *guarded;                    /* once the guard runs: how much is in the ring */

static int look(int suspended)                                  /* 0: process absent or temporarily unreadable */
{
  static u32 told[4] = { 99, 99, 99, 99 };
  u32 client;
  u8 stream = 0;
  if (!peek(CLIENT, &client, 4)) return 0;
  is.client = client;
  is.settings = client ? word(client + 0x3C) : 0; is.told = client ? word(client + 0x2C) : 0;
  if (is.settings) is.settings += 0x60;
  is.screen = word(SCREEN); is.input = word(INPUT);
  is.session = word(SESSION); is.status = word(STATUS); if (!is.screen || !peek(is.screen + 0x1C, &is.owner, 4)) is.owner = ~0u;
  is.stream_known = peek(STREAM, &stream, 1); is.stream = stream;
  if (is.status != SAID_MEDIA || loaned(is.owner)) media_entry = 0;
  else if (!media_entry && opening_attach && !suspended && !handoff_pending &&
           full && wanted && armed && !taken && is.owner == OWNER_CAR &&
           (carplay_link == LINK_READY || is.session <= 2)) {
    /* A disconnected foreground wait can land on the ordinary media
     * menu while the cable is out. No video request is made until the
     * real link comes up. A selection during playback still wins. */
    media_entry = 1;
    LOG("[entry] foreground cable wait on media page");
  }
  if (guarded && !is.stream && (player_gets == ALL || !*guarded)) player_gets = FIRST;
  if (told[0] != is.session || told[1] != is.status || told[2] != is.owner || told[3] != is.stream)
    LOG("[car] iPhone %u, on the screen %u, owner %u, stream %u", told[0] = is.session, told[1] = is.status, told[2] = is.owner, told[3] = is.stream);
  int phone = is.session == 3 || is.session == 4;
  int size = refused || ending ? 0 : (suspended || handoff_pending || interrupted(0)) ? carplay_size : sizes();
  if (size < 0) {
    refused = restore_sizes() ? LINK_CLOSED : LINK_DIRTY;
    wanted = 0; size = new_size = 0;
  }
  carplay_size = size;
  carplay_link = refused ? refused : phone ? LINK_PHONE : LINK_READY;
  return 1;
}

/* ---- the picture's place, for touches ---- */
/* Independent snapshots for DiPO and its touch thread. If the OEM rewrites
 * either rectangle it owns the new coordinates. Never replay stale geometry. */
typedef struct { u32 addr, original[4], applied[4]; } touch_rect;
static touch_rect input_rect, thread_rect;
static void set_rect(touch_rect *r, u32 addr, const u32 *area)
{
  u32 current[4];
  if (!peek(addr, current, 16) || !memcmp(current, area, 16)) return;
  if (r->addr != addr || memcmp(current, r->applied, 16)) memcpy(r->original, current, 16);
  if (poke(addr, area, 16)) { r->addr = addr; memcpy(r->applied, area, 16); }
}
static void place_touches(const u32 *area)
{
  if (!is.input || word(INPUT) != is.input || word(STATUS) != said ||
      !word(is.input + 0x38) || word(is.screen + 0x1C) != OWNER_PHONE) return;
  u32 thread = word(is.input + 8);
  set_rect(&input_rect, is.input + 0xC, area);
  if (thread) set_rect(&thread_rect, thread + 0xF0, area);
}
static int restore_rect(touch_rect *r, int is_thread)
{
  /* Re-read pointers on each attempt. Do not replay a previous object's
   * coordinates or overwrite a new rectangle supplied by the unit. */
  for (int attempt = 0; r->addr && attempt < 2; attempt++) {
    u32 input, thread = 0, current[4];
    if (!peek(INPUT, &input, 4) || !input) continue;
    if (is_thread && (!peek(input + 8, &thread, 4) || !thread)) continue;
    u32 addr = is_thread ? thread + 0xF0 : input + 0xC;
    if (addr != r->addr) { r->addr = 0; break; }
    if (!peek(addr, current, 16)) continue;
    if (memcmp(current, r->applied, 16) || store_checked(addr, r->original, 16)) r->addr = 0;
  }
  return !r->addr;
}
static int restore_touches(void)
{
  int a = restore_rect(&input_rect, 0);
  int b = restore_rect(&thread_rect, 1);
  if (a && b) return 1;
  refused = carplay_link = LINK_DIRTY;
  armed = wanted = new_size = 0;
  LOGE("[car] could not verify touch restoration");
  return 0;
}

/* ---- taking the screen for the phone, and giving it back ---- */
static const u8 no = 0;

/* A reply may arrive several seconds after the physical connection has
 * changed. Observe the same session state as look(), without mistaking a
 * failed read for an unplug or applying the old reply to the next phone. */
static int unplug_in_wait;
static int wait_status(u32 v)                          /* a call is only noted down; its one thread for all of this comes to it later */
{
  u32 t = GetTickCount();
  for (; GetTickCount() - t < 3000; Sleep(5)) {
    u32 status = word(STATUS);
    if (!available_now()) return 0;
    if (v == SAID_CARPLAY && status != v && GetTickCount() - t >= 50) {
      u32 link;
      if (peek(SESSION, &link, 4) && link == 1) {
        unplug_in_wait = 1;
        return 0;
      }
    }
    if (status == v) { LOG("[car] %u taken in after %u ms", v, GetTickCount() - t); return 1; }
    if (priority_ui(status) || (v == SAID_CARPLAY && (ending || !full || !wanted))) return 0;
  }
  LOGE("[car] %u is not taken in", v);
  return 0;
}

/* As the screen is already noted as the phone's, DiPO.exe asks the phone but does not ask the menu to switch to its own CarPlay page,
 * which would end this one. Then its note of what the menu said is put back, so that the menu's next word counts as news. */
static int take(void)
{
  said = is.status;
  LOG("[car] asking the phone for its screen; the menu said %u", said);
  log_sync();
  if (ending || !full || !wanted || word(STATUS) != said || !available_now()) return 0;
  u8 old_block;
  u32 old_kind;
  if (!is.screen || !peek(ASK_NOT, &old_block, 1) || !peek(ASK_KIND, &old_kind, 4) ||
      !poke_word(is.screen + 0x1C, OWNER_PHONE)) return 0;
  if (!poke_word(ASK_KIND, 0) || !poke(ASK_NOT, &no, 1) ||
      !say(SAID_CARPLAY) || !wait_status(SAID_CARPLAY) ||
      word(STATUS) != SAID_CARPLAY || !poke_word(STATUS, said)) {
    if (!handoff_pending && word(STATUS) == said && word(SCREEN) == is.screen && word(is.screen + 0x1C) == OWNER_PHONE) {
      poke(ASK, &no, 1);
      poke(ASK_NOT, &old_block, 1);
      poke_word(ASK_KIND, old_kind);
      poke_word(is.screen + 0x1C, is.owner);
    }
    return 0;
  }
  taken = 1;
  is.status = said;
  return 1;
}

static void give_back(void)
{
  if (!taken) return;
  taken = 0;
  is.status = word(STATUS); is.owner = word(is.screen + 0x1C);
  LOG("[car] giving the screen back; the menu said %u, owner %u", is.status, is.owner);
  if (is.status != said || !available_now()) return;                       /* the menu has done it */
  poke(ASK, &no, 1);                                   /* if it has not asked yet, it must not: the phone's answer would bring up the unit's own CarPlay */
  if (is.owner >= OWNER_PHONE && poke_word(STATUS, SAID_CARPLAY)) {
    if (say(SAID_OTHER) && wait_status(SAID_OTHER)) {
      if (word(STATUS) == SAID_OTHER) poke_word(STATUS, said);
    } else if (word(STATUS) == SAID_CARPLAY) poke_word(STATUS, said);
  }
}

/* ---- the ring. A record is its length, the data, and zeros up to a multiple of 4; it goes on at the start of the data where it does not
 * fit. Each picture is two records: 8 bytes of time, then H.264. The writer moves `put` on after the length and after the data. */
#define RING 0x70800u
typedef struct { u32 magic, put, got, used, readers, stop; u8 data[RING]; } ring_map;      /* stop: the reader is to end, once it is empty */
static volatile ring_map *ring;
static HANDLE ring_lock, ring_event;
static u8 *picture;
static u32 picture_capacity;
/* Only the reader owns this spare. After handing off a packet the returned
 * allocation may be smaller or empty. Grow outside the decoder lock. */
static int reserve_picture(u32 n)
{
  if (n <= picture_capacity) return 1;
  u32 cap = (n + 65535u) & ~65535u;
  u8 *next = ihu_alloc(cap);
  if (!next) return 0;
  if (picture) ihu_free(picture);
  picture = next;
  picture_capacity = cap;
  return 1;
}
static u32 at, seen, was_behind;                       /* where we are; `put` a round ago: what is before it has surely arrived in memory */
static u32 first_seen, got_before, got_moved;
static int begun, need_key, lost, after_timestamp;
static struct { u32 pictures, bytes, keys, most, freed; } count;
static u32 came;                                       /* when the last picture did */
static h264_sps stream_is;

/* The unit's player is set up for 748 x 480 and its decoder fails with anything larger. So larger pictures are taken out before it sees them,
 * and it goes on waiting for its first one, as it does while nothing moves on the phone. Of the threads that wait for the ring's event only the
 * most urgent one is woken: this one. Two signals are not for it and are given back: "stop", for which the player is waited for, and pictures of
 * the unit's own size. read_ring() finds the pictures all the same, as it goes by `put` only. This runs from an iPhone's connection on, as the
 * unit's own CarPlay page may be the one that asks for the pictures. */
static struct { _Atomic u32 hidden, slipped; } gate;

static int first_is_large(void)                        /* at `got`: 8 bytes of time with their length, a picture's length, its first unit's length, that unit */
{
  u8 b[64];
  h264_sps s;
  for (u32 i = 0; i < sizeof b; i++) b[i] = ring->data[(ring->got + 16 + i) % RING];
  u32 n = (u32)b[0] << 24 | b[1] << 16 | b[2] << 8 | b[3];
  return h264_read_sps(&s, b + 4, n < 60 ? n : 60) && (s.width > (int)unit_size[0] || s.height > (int)unit_size[1]);
}

static DWORD guard(void *unused)
{
  u32 left = 0;                                        /* where `got` was put last */
  (void)unused;
  touch_stack(2);
  for (;;) {
    if (player_gets == ALL) { Sleep(20); continue; }
    DWORD r = WaitForSingleObject(ring_event, 100);
    if (r && r != 258) { LOGE("[ring] its event cannot be waited for: %x", r); player_gets = ALL; continue; }
    r = WaitForSingleObject(ring_lock, 1000);
    if (r && r != 0x80) continue;                      /* 0x80: ours, though another program ended with it */
    if ((ring->got | ring->put) & 3 || ring->got > RING || ring->put > RING || ring->used > RING) { ReleaseMutex(ring_lock); continue; }
    if (ring->used) {
      if (player_gets == FIRST) player_gets = !ring->stop && first_is_large() ? NONE : ALL;
      if (player_gets == NONE && ring->got != left) gate.slipped++;
      if (player_gets == NONE && *(volatile u32 *)(ring->data + ring->got % RING) == 8) { ring->got = ring->put; ring->used = 0; gate.hidden++; }
    }
    left = ring->got;
    int others = ring->used || ring->stop;
    if (others) SetEvent(ring_event);
    ReleaseMutex(ring_lock);
    if (others) Sleep(10);                             /* so that it is the other one that waits now */
  }
  return 0;
}

static int open_ring(void)
{
  if (!ring) {
    volatile ring_map *r = shared(L"DIPOQUEUEMEM");
    if (!r) return 0;
    if (r->magic != 0x11435612) { LOGE("[ring] another form: %x", r->magic); UnmapViewOfFile((void *)r); return 0; }
    ring_lock = CreateMutexW(0, 0, L"DIPOQUEUELOCK"); ring_event = CreateEventW(0, 0, 0, L"DIPOQUEUEEVENT");
    ring = r;
    if (!reserve_picture(65536) || !ring_lock || !ring_event || !thread_start("guard", guard, 0, 0, 100)) {
      if (picture) ihu_free(picture);
      if (ring_lock) CloseHandle(ring_lock);
      if (ring_event) CloseHandle(ring_event);
      UnmapViewOfFile((void *)r);
      ring = 0; picture = 0; picture_capacity = 0;
      return 0;
    }
    guarded = &r->used;
    if (!is.stream) player_gets = FIRST;
  }
  if (ring->put > RING || ring->got > RING || ring->used > RING || ((ring->put | ring->got) & 3)) return 0;
  at = seen = ring->put; was_behind = 0;
  got_before = ring->got; got_moved = GetTickCount();
  begun = after_timestamp = 0; first_seen = 0; need_key = 1; lost = 0;
  LOG("[ring] open: put %u, got %u, used %u, %u open it", ring->put, ring->got, ring->used, ring->readers);
  return 1;
}

/* The phone sends each unit with its length in front, 4 bytes, the highest first. The decoder wants start codes, which are as long. */
void set_start_codes(u8 *p, u32 n)
{
  static const u8 code[4] = { 0, 0, 0, 1 };
  u32 i, k;
#define UNIT_BYTES (k = (u32)p[i] << 24 | p[i + 1] << 16 | p[i + 2] << 8 | p[i + 3])
  for (i = 0; n - i > 4 && UNIT_BYTES && k <= n - i - 4; i += 4 + k) ;
  if (i != n) return;                                  /* those are no lengths */
  for (i = 0; i < n; i += 4 + k) { UNIT_BYTES; memcpy(p + i, code, 4); }
}

static void show_picture(u32 n, u32 now)
{
  static int odd;
  h264_info i;
  set_start_codes(picture, n);
  h264_look(&i, picture, n);
  if (!i.starts || i.bad) { if (odd++ < 5) { char h[80]; LOGE("[ring] %u bytes that are no H.264: %s", n, hex_text(h, sizeof h, picture, n, 16)); } return; }
  count.pictures++; count.bytes += n; came = now;
  if (n > count.most) count.most = n;
  if (i.sps) {
    h264_sps s = {0};
    char h[200];
    LOG("[ring] settings in %u bytes, units %x: %s", n, i.types, hex_text(h, sizeof h, i.sps, i.sps_bytes, 40));
    int valid = h264_read_sps(&s, i.sps, i.sps_bytes) && !((s.width | s.height) & 1);
    /* A size preference is not a negotiated screen. Trust only a valid,
     * visible SPS. Never feed short frames into a full-size decoder. */
    if (!valid || !native_frame(s.width, s.height) ||
        s.coded_w != ((FULL_W+15)&~15) || s.coded_h != ((FULL_H+15)&~15) || ((s.left|s.top)&1)) {
      u32 shape = valid ? ((u32)s.width << 16) | (u32)s.height : 0;
      if (!mismatch || source_shape != shape)
        LOG("[native] rejected %dx%d, waiting for 748x856", valid ? s.width : 0, valid ? s.height : 0);
      if (!mismatch) { mismatch_since = now; mismatch = 1; }
      source_shape = shape;
      carplay_live = LIVE_ASKED;
      if (carplay_w) {
        carplay_w = carplay_h = 0;
        video_stop();
        memset(&stream_is, 0, sizeof stream_is);
        touch_epoch++;
      }
      need_key = 1;
      return;
    }
    source_shape = ((u32)s.width << 16) | (u32)s.height;
    mismatch = 0;
    if (s.width != stream_is.width || s.height != stream_is.height ||
        s.left != stream_is.left || s.top != stream_is.top || !carplay_w) {
      stream_is = s;
      LOG("[ring] the phone sends %dx%d, profile %d, level %d", s.width, s.height, s.profile, s.level);
      LOG("[native] coded %dx%d, crop origin %d,%d", s.coded_w, s.coded_h, s.left, s.top);
      video_start(s.coded_w, s.coded_h, s.left, s.top, s.width, s.height);
      /* A resolution switch begins another frame epoch, even without
       * a disconnect. Discard an outstanding press on the old image. */
      first_draw = screen_drawn;
      touch_epoch++;
      carplay_h = s.height; carplay_w = s.width;
      LOG("[view] source %dx%d, viewport %dx%d", s.width, s.height, area_w, area_h);
      need_key = 1;
    }
  }
  if (!native_source()) return;
  int idr = (i.types & (1u << 5)) != 0;
  u32 prefix = i.body == ~0u ? n : i.body;
  if (idr) { count.keys++; need_key = 0; }
  if (need_key) {
    /* SPS/PPS alone cannot seed prediction. Preserve configuration bytes
     * preceding a P slice, then wait for a real IDR after handoff. */
    if ((i.sps || i.pps) && prefix) video_push(&picture, &picture_capacity, prefix, now, prefix, 0);
    return;
  }
  video_push(&picture, &picture_capacity, n, now, prefix, idr);
}

static void read_ring(u32 now)
{
  if (at > RING || seen > RING || ring->put > RING || ((at | seen | ring->put) & 3)) { lost = 1; return; }
  u32 end = seen, behind = (ring->put - at + RING) % RING;
  seen = ring->put;
  __sync_synchronize();
  if (behind < was_behind) { LOGE("[ring] overtaken by the writer"); at = seen; was_behind = 0; lost = 1; return; }
  if (ring->got != got_before || !ring->used) { got_before = ring->got; got_moved = now; if (first_seen) begun = 1; }
  if (!begun) {                                        /* the unit's player goes first: it gets its decoder before we ask for one */
    was_behind = behind;
    if (behind && !first_seen) { first_seen = now; got_moved = now; LOG("[ring] something comes"); }
    if (!first_seen || now - first_seen < 2000) return;
    LOG("[ring] the unit's player has taken nothing for two seconds");
    begun = 1;
  }
  while (video_room() > 1) {
    if (at == RING && end != RING) at = 0;
    if (at == 0 && end == RING) break;
    if (at == end || at + 4 == end) break;             /* nothing, or only its length */
    u32 n = *(volatile u32 *)(ring->data + at), from = at + 4, part = RING - from;
    if (!n || n > RING - 8) { LOGE("[ring] a length of %x at %u", n, at); at = seen; lost = 1; break; }
    /* The writer publishes the length ahead of the data. Never advance
     * through a record that was only partly visible in the last snapshot. */
    if (4 + ((n + 3) & ~3u) > (end + RING - at) % RING) break;
    if (n < part) part = n;
    /* The timestamp body is never consumed. A second eight-byte record
     * can be a PPS, so it must still go through full validation. */
    int timestamp = !after_timestamp && n == 8;
    if (!timestamp) {
      if (!reserve_picture(n)) { LOGE("[ring] no room for %u bytes", n); lost = 1; break; }
      if (part) copy_fast(picture, (const void *)(ring->data + from), part);
      if (part < n) copy_fast(picture + part, (const void *)ring->data, n - part);
    }
    u32 next = part < n ? ((n + 3) & ~3u) - part : from + ((n + 3) & ~3u);
    if ((ring->put - at + RING) % RING < behind) { LOGE("[ring] overtaken by the writer while reading"); at = ring->put; lost = 1; break; }
    behind = (ring->put - next + RING) % RING;
    at = next;
    /* A separate PPS may itself be exactly eight bytes. Only the first
     * member of a timestamp/video pair may be skipped as a timestamp. */
    if (timestamp) after_timestamp = 1;
    else { after_timestamp = 0; show_picture(n, now); }
  }
  was_behind = (ring->put - at + RING) % RING;
  if (ring->used > RING / 2 && now - got_moved > 1000 && was_behind < RING / 4 && !WaitForSingleObject(ring_lock, 20)) {
    ring->got = ring->put; ring->used = 0;             /* the unit's player does not read: the writer would wait for it, half a second for each picture */
    SetEvent(ring_event);
    ReleaseMutex(ring_lock);
    if (!count.freed++) LOG("[ring] the unit's player does not read any more: the ring is emptied for it");
    got_moved = now;
  }
}

static u32 free_memory(void)                           /* in MB, of the whole unit */
{
  static void (*status)(u32 *);
  u32 m[8] = { sizeof m };
  if (!status) status = dll_function(dll_load("coredll.dll"), "GlobalMemoryStatus");
  if (status) status(m);
  return m[3] >> 20;
}

/* Only a confirmed foreground surface may opt into native video. */
static void process_touch(int reset);

/* ---- the thread that does all this ---- */
static void end_live(int how)
{
  full_history = 0;
  LOG("[car] end (%d): %u pictures, %u key pictures, %u kB, the largest %u bytes, emptied %u times; decoded %u, drawn %u", how, count.pictures, count.keys, count.bytes >> 10, count.most, count.freed, video_pictures, screen_drawn);
  if (gate.hidden) LOG("[ring] the unit's player: %u pictures kept from it, %u times it was faster", gate.hidden, gate.slipped);
  gate.hidden = gate.slipped = 0;
  projection_id++;
  reconnect_request = 0;
  carplay_live = how;
  process_touch(1);
  video_stop();
  give_back();
  /* A rejected short source has no frame. Keep the unchanged foreground
   * menu eligible while waiting for the requested cable cycle. */
  if (!opening_attach || how != LIVE_NO || !full || !wanted) media_entry = 0;
  if (!unreadable) restore_touches();
  carplay_w = carplay_h = 0; source_shape = 0; mismatch = 0; memset(&stream_is, 0, sizeof stream_is); memset(&count, 0, sizeof count);
}

static DWORD worker(void *unused)
{
  u32 looked = 0, listed = 0, changed = 0, since = 0, tries = 0, decoded = 0, decoded_at = 0, given = 0, reported = 0;
  int ready = 0, state = 0, suspended = 0, visible = 0;
  int opened = 0, waiting_ring = 0, prior_native = 0;
  u32 waiting_epoch = 0, wait_picture_at = 0, confirmed_packets = 0;
  int waiting_picture = 0, repainted = 0;
  u32 ring_since = 0, ring_check = 0;
  u32 drawn = 0, drawn_at = 0, last_probe = 0, missing_at = 0;
  int check_camera_owner = 0;
  int missing = 0, was_connected = 0, camera_seen = 0, wait_next_link = 0;
  int reported_size = -1, retry_decode = 0, resume_decode = 0, settling = 0;
  u32 retired_at = 0, wait_from = 0;
  int late_reply = 0, restarted_service = 0;
  int wire = WIRE_IDLE, wire_used = 0;
  u32 wire_at = 0;
  projection_id = 1;
  (void)unused;
  touch_stack(8);
  for (;; Sleep(ready ? 4 : 100)) {
    u32 now = GetTickCount();
    if (ending) {
      entry_at = clear_at = reconnect_request = 0;
      carplay_live = LIVE_NO;
      if (state) end_live(LIVE_NO);
      if (ready) {
        int coords = restore_touches();
        if (!restore_sizes() || !coords) { carplay_link = LINK_DIRTY; LOGE("[car] exit with unverified parameters"); }
      }
      video_wait_stopped();
      close_calls();
      if (dipo) { CloseHandle(dipo); dipo = 0; }
      log_sync();
      ending = 2;
      return 0;
    }
    if (!wanted) resume_decode = retry_decode = settling = late_reply = 0;
    if (ready && now - listed > 2000) { listed = now; programs(); }
    /* A tile may continue an existing feed only. Never acquire the screen
     * or renegotiate a video session from the home page. */
    int mode = surface;
    int transient = mode == SURFACE_MOVING && now - moving_since < 350;
    int preview = state && taken && (transient || (mode == SURFACE_TILE && carplay_live == LIVE_YES));
    int go = wanted && (full || preview);
    if ((new_size && full && ready && !suspended) || now - looked >= (state || suspended || armed || full || !ready ? 20u : 200u)) {
      looked = now;
      static u32 searched;
      if (!ready) {
        if (searched && now - searched < 2000) continue;
        searched = now | 1;
        if (carplay_link < 0 || !(dipo_id = programs())) continue;
        dipo = open_process(0, 0, dipo_id);
        if (!dipo) dipo = open_process(0x1F0FFF, 0, dipo_id);
        LOG("[car] DiPO.exe is process %x, handle %x, error %u", dipo_id, (u32)dipo, dipo ? 0 : GetLastError());
        carplay_link = dipo ? known() : LINK_CLOSED;
        ready = carplay_link > 0; looked = now - 250;
        continue;
      }
      if (!look(suspended)) {
        full_history = media_entry = opening_attach = 0;
        wire = WIRE_IDLE;
        carplay_refresh = REFRESH_OFF;
        entry_at = clear_at = reconnect_request = 0;
        retry_decode = settling = late_reply = grant_retry = 0;
        camera_return = RETURN_NONE;
        departed_at = camera_request_at = 0;
        /* A failed read is not proof the process died. Keep the handle and
         * snapshots until the same objects are readable, without rearming. */
        if (unreadable && now - last_probe < 500) continue;
        last_probe = now;
        u32 pid = programs();
        if (!listed_ok || pid == dipo_id) {
          if (!unreadable) LOG("[car] read interrupted; retaining snapshots");
          unreadable = suspended = 1; changed = now;
          armed = wanted = new_size = taken = handoff_pending = 0;
          if (state) { state = 0; end_live(LIVE_PAUSED); }
          carplay_live = LIVE_PAUSED; carplay_link = LINK_CLOSED;
          continue;
        }
        LOGE("[car] DiPO.exe has ended");
        restarted_service = wanted && full && !ending;
        close_calls(); taken = ready = opened = waiting_ring = suspended = 0;
        ring_check = 0;
        was_connected = 0;
        input_rect.addr = thread_rect.addr = 0; player_gets = ALL; carplay_link = LINK_NONE; carplay_size = 0;
        armed = wanted = new_size = refused = unreadable = handoff_pending = 0;
        memset(&saved, 0, sizeof saved);
        CloseHandle(dipo); dipo = 0;
        if (state) { state = 0; end_live(LIVE_NO); }
        else carplay_live = LIVE_NO;
        continue;
      }
      if (unreadable) {
        unreadable = 0;
        restore_touches();
        changed = now;
      }
    }
    if (!ready || unreadable) {
      wire = WIRE_IDLE;
      carplay_refresh = REFRESH_OFF;
      camera_return = RETURN_NONE;
      source_shape = 0; wait_next_link = 0;
      continue;
    }
    int connected = carplay_link == LINK_PHONE;
    if (!connected) wire_used = 0;
    if (!connected || !wanted) carplay_refresh = REFRESH_OFF;
    if (wire && (!connected || !wanted || !armed || !full || mode != SURFACE_FULL ||
                 handoff_pending || interrupted(suspended) || video_blocked() || screen_failed() ||
                 (wire >= WIRE_FRAMES && is.status != said))) {
      if (wire >= WIRE_RELEASE) {
        LOG("[wire] cancelled by link, layout or priority change");
        /* Don't let the ordinary start path resurrect an interrupted
         * refresh after a paired layout change or a camera handback. */
        if (handoff_pending || interrupted(suspended) || is.status != said) taken = 0;
        if (state) end_live(LIVE_NO);
        state = settling = waiting_ring = 0;
        wait_next_link = wanted && connected;
        source_shape = 0;
        carplay_refresh = wait_next_link ? REFRESH_CANCELLED : REFRESH_OFF;
        carplay_live = LIVE_NO;
      }
      wire = WIRE_IDLE;
    }
    if (reported_size != carplay_size) {
      reported_size = carplay_size;
      LOG("[native] request state %d, connected=%d, requested=%d", reported_size, connected, wanted);
    }
    if (wait_next_link && (!connected || !wanted)) {
      source_shape = 0;
      wait_next_link = 0;
    }
    if (was_connected != connected) {
      LOG("[session] link %s during %s, requested=%d", connected ? "up" : "down",
          (carplay_live == LIVE_YES || carplay_live == LIVE_STALE) ? "playback" : carplay_live == LIVE_PAUSED ? "handoff" :
          state ? "connection" : "idle", wanted);
      if (!connected) {
        restarted_service = 0;
        if (!opening_attach) media_entry = 0;
        grant_retry = reconnect_request = 0;
        retry_decode = wanted && full;
        settling = 0;
      } else {
        LOG("[session] phone connected, audio route unobserved");
      }
      was_connected = connected;
    }
    if (wait_next_link) finish_camera_start();
    if (!connected || ending || video_blocked() || screen_failed() || !armed) {
      resume_decode = 0;
      full_history = 0;
      departed_at = camera_request_at = 0;
      camera_return = RETURN_NONE;
    }
    if (!wanted || !connected || ending || video_blocked() || screen_failed()) {
      waiting_ring = 0;
    }
    /* Priority UI owns both rendering and input. Never reassert ownership while
     * interrupted. Discard buffered data and wait for a clean screen transition. */
    if (handoff_pending || interrupted(suspended)) {
      full_history = media_entry = opening_attach = 0;
      waiting_ring = grant_retry = 0;
      late_reply = 0;
      entry_at = clear_at = reconnect_request = 0;
      handoff_pending = 0;
      /* The system can shrink a playing page while it owns the camera.
       * Remember only a confirmed, active full-screen session. Other
       * interruptions, a disconnected phone or a user exit disarm it. */
      if (!suspended) {
        /* A second reverse can interrupt the small pending return window.
         * Keep only this already confirmed camera handback. */
        if (camera_return == RETURN_READY && recent(now, released_at, CAMERA_HIDDEN_MS) &&
            (is.status == SAID_CAMERA || is.owner == 1 || is.owner == 2))
          camera_return = RETURN_PAUSED;
        /* Calls and other priority views may also interrupt the decoder.
         * Remember one retry only for an established foreground picture.
         * This flag never requests a layout or starts a projection. */
        resume_decode = wanted && armed && connected && state && visible &&
                        carplay_live == LIVE_YES && native_source() &&
                        (full || (transient && from_full));
        camera_seen = 0;
      }
      if (!suspended && wanted && connected && armed &&
          ((state && carplay_live == LIVE_YES) || starting_camera(camera_return)) &&
          (full || (transient && from_full)) && (is.status == SAID_CAMERA || loaned(is.owner))) {
        camera_return = RETURN_PAUSED;
      }
      if (is.status == SAID_CAMERA && is.owner == 2) {
        /* The HMI may already have completed a shrink/hide, or a
         * second reverse may interrupt an unconfirmed request. Neither
         * condition alone is enough: require both camera and owner. */
        if (connected && armed && !ending && !screen_failed() && !video_blocked() &&
            (recent(now, departed_at, CAMERA_SKEW_MS) ||
             recent(now, camera_request_at, RETURN_WINDOW_MS))) {
          camera_return = RETURN_PAUSED;
          LOG("[session] camera matched preceding full view");
        }
        departed_at = camera_request_at = 0;
        if (camera_return == RETURN_PAUSED) camera_seen = 1;
      }
      if ((is.status != SAID_CAMERA && is.status != SAID_OTHER && is.status != SAID_CARPLAY) ||
          is.owner > 4 || camera_return == RETURN_READY) {
        camera_return = RETURN_NONE;
        departed_at = camera_request_at = 0;
      }
      missing = 0;
      if (!suspended) {
        LOG("[car] suspending for vehicle UI %u", is.status);
        taken = 0;
        if (state) { state = 0; end_live(LIVE_PAUSED); }
        else carplay_live = LIVE_PAUSED;
      }
      suspended = 1; changed = now;
      continue;
    }
    if (suspended) {
      if (now - changed < 800 || looked != now) continue;
      if (video_blocked() || screen_failed()) {
        /* Priority really ended. Expose the error instead of leaving the
         * panel transparent. Keep unconfirmed decoder memory isolated. */
        camera_return = RETURN_NONE;
        suspended = armed = wanted = new_size = 0;
        if (saved.active && !restore_sizes()) carplay_link = refused = LINK_DIRTY;
        carplay_live = LIVE_NO_DECODER;
        LOGE("[car] vehicle UI released with video unavailable");
        continue;
      }
      if (!video_drained()) continue;
      if ((camera_seen || resume_decode) && wanted && armed && connected && full)
        retry_decode = RETRY_HANDOFF;
      resume_decode = 0;
      if (camera_seen && camera_return == RETURN_PAUSED && armed && connected &&
          (is.status == SAID_OTHER || is.status == SAID_CARPLAY) && !loaned(is.owner)) {
        /* A retained full layout needs no second grant. A parked window
         * still has to receive one from the GUI. Do not reinstate a
         * cancelled handback if the user left during decoder drain. */
        released_at = now;
        return_delay = is.status == SAID_OTHER ? RETURN_WAIT_MS : FACTORY_WAIT_MS;
        int next = RETURN_IN_PLACE;
        if (!full || !wanted) {
          wanted = 0;
          next = RETURN_READY;
        }
        int expected = RETURN_PAUSED;
        __c11_atomic_compare_exchange_strong(&camera_return, &expected, next,
                                             __ATOMIC_SEQ_CST, __ATOMIC_SEQ_CST);
      } else camera_return = RETURN_NONE;
      suspended = 0; carplay_live = LIVE_NO;
      looked = now - 250;
      LOG("[car] vehicle UI released");
      continue;
    }
    if (looked == now) {
      clear_at = (is.status == SAID_OTHER || is.status == SAID_CARPLAY) && !loaned(is.owner) ? now : 0;
      if (is.status == SAID_MEDIA) {
        departed_at = camera_request_at = 0;
        finish_camera_start();
      }
      entry_at = is.status == SAID_MEDIA && is.owner == OWNER_CAR ? now : clear_at;
    }
    if (camera_return == RETURN_READY && ((full && wanted) || (!clear_at && looked == now) ||
        now - released_at >= CAMERA_HIDDEN_MS)) {
      camera_return = RETURN_NONE;
      if (mode == SURFACE_OFF) carplay_show(0, 0);
    }
    if (screen_failed() || video_blocked()) {
      if (carplay_live != LIVE_NO_DECODER)
        LOGE("[session] video unavailable, stop reconnecting");
      retry_decode = settling = 0;
      reconnect_request = 0;
      go = armed = wanted = new_size = 0;
      if (state) { state = 0; end_live(LIVE_NO_DECODER); }
      else carplay_live = LIVE_NO_DECODER;
    }
    if (!armed && saved.active && !refused) {
      if (state) { state = 0; end_live(LIVE_NO); }
      if (!restore_sizes()) carplay_link = refused = LINK_DIRTY;
      looked = now - 250;
      continue;
    }
    /* Keep the prepared queue available across a foreground transition.
     * Do not spin on a queue which has not yet been published. */
    if (!go && !opened && saved.active && connected && (!ring_check || now - ring_check >= 200)) {
      opened = open_ring();
      ring_check = opened ? 0 : now;
    }
    /* A late-opened application may have missed the original handshake.
     * Do not request video again until a fresh observation confirms the
     * previous stream stopped, the screen was returned, and the old
     * decoder is drained. No stop/start of the phone or its USB link. */
    if (wire == WIRE_RELEASE || wire == WIRE_REQUEST) {
      if (now - wire_at >= WIRE_RELEASE_MS + (wire == WIRE_REQUEST ? 3000u : 0u) ||
          (looked == now && (is.status != said || !carplay_priority_clear()))) {
        LOG("[wire] release or permission unconfirmed, stopping");
        wire = WIRE_IDLE;
        state = settling = waiting_ring = 0;
        carplay_refresh = REFRESH_CANCELLED;
        source_shape = 0;
        carplay_live = LIVE_NO;
        wait_next_link = 1;
        continue;
      }
      if (looked != now || now - wire_at < RECONNECT_SETTLE_MS ||
          !is.stream_known || is.stream || is.owner != OWNER_CAR || !video_drained()) continue;
      wire = WIRE_REQUEST;
      wait_next_link = 0;
    }
    if (!state) {
      if (!go) { waiting_ring = 0; if (carplay_live > 0) carplay_live = LIVE_NO; continue; }
      /* A camera grant can race a media selection in the same HMI turn.
       * Recheck the owner on a fresh poll after one observation interval.
       * The layout grant alone never confirms a return of the stream. */
      if (camera_return == RETURN_STARTING && grant_retry == RETRY_HANDOFF &&
          (looked != now || !clear_at || (int)(now - grant_at) < 20)) continue;
      if (late_reply) {
        /* Do not queue requests behind a busy receiver. Keep observing
         * the link and system UI. A late status still has to pass the
         * normal ownership delay and a fresh projection request below. */
        if (!connected || (is.status != SAID_CARPLAY && now - wait_from < 10000)) continue;
        late_reply = 0;
        LOG("[session] resuming after interrupted acknowledgement");
      }
      if (settling && now - retired_at < RECONNECT_SETTLE_MS) continue;
      if (wait_next_link || carplay_link != LINK_PHONE || new_size || !video_prepare()) continue;
      settling = 0;
      /* A new link can become visible before its video queue. Retry at
       * most every 200 ms in this session, with no UI sleep or AV reset. */
      if (ring_check && now - ring_check < 200) continue;
      if (!open_ring()) {
        if (!waiting_ring) {
          waiting_ring = 1; ring_since = now;
          carplay_live = LIVE_ASKED;
          LOG("[session] waiting for video queue");
        }
        ring_check = now;
        if (now - ring_since < 2000) continue;
        waiting_ring = 0;
        armed = wanted = 0; end_live(LIVE_NO_RING); continue;
      }
      if (waiting_ring) LOG("[session] video queue ready after %u ms", now - ring_since);
      opened = 1; waiting_ring = 0; ring_check = 0;
      int retry = __c11_atomic_exchange(&grant_retry, 0, __ATOMIC_SEQ_CST);
      if (retry == RETRY_ATTACHED) {
        if (!wire_used && carplay_size == 1 && full && carplay_priority_clear())
          wire = WIRE_WATCH;
        retry = RETRY_ENTRY;
      }
      if (retry) retry_decode = retry;
      LOG("[car] CarPlay is to be shown; size %d", carplay_size);
      tries = 0; changed = now - 1000; taken = 0;
      carplay_live = LIVE_ASKED;
      state = 1;
    }
    /* Short HMI transitions must neither drop a pending connect nor
     * permit new acquisition until the new layout has been confirmed. */
    if (transient && !taken && wanted && connected) { process_touch(1); continue; }
    if (!go || carplay_link != LINK_PHONE) { LOG("[car] %s", !wanted ? "stopped" : !full ? "not in full view any more" : "the iPhone is gone"); state = 0; end_live(LIVE_NO); continue; }

    unsigned restart = reconnect_request;
    if (restart && looked == now) {
      reconnect_request = 0;
      if (restart == projection_id && full && taken && wanted && is.status == said &&
          connected && (carplay_live == LIVE_YES || carplay_live == LIVE_STALE)) {
        LOG("[session] requested fresh projection, audio route unobserved");
        state = 0;
        end_live(LIVE_ASKED);
        retired_at = GetTickCount(); settling = 1; retry_decode = 1;
        continue;
      }
    }
    if (taken && is.status != said) {                  /* the menu shows something else: a call, the camera, a message. It has taken the screen back itself */
      LOG("[car] the menu now says %u, it said %u", is.status, said);
      taken = 0; tries = 0; changed = now;
      carplay_live = LIVE_ASKED; process_touch(1);
    }
    /* if the menu said "CarPlay" last and this page is there all the same for three seconds, that is out of date */
    if (!full && !taken) { state = 0; end_live(LIVE_NO); continue; }
    if (!taken && !carplay_w && !video_drained()) {
      if (video_blocked()) { state = armed = wanted = 0; end_live(LIVE_NO_DECODER); }
      continue;
    }
    if (!taken && (is.status == SAID_MEDIA || is.status == SAID_OTHER ? now - changed > 500 : is.status == SAID_CARPLAY && now - changed > 3000)) {
      unplug_in_wait = 0;
      if (wire == WIRE_REQUEST) {
        LOG("[wire] requesting one fresh projection on the same link");
        source_shape = 0;
        wire = WIRE_FRAMES;
      }
      if (tries++ >= 3 || !take()) {
        if (wire == WIRE_FRAMES && !unplug_in_wait && wanted && connected && !ending) {
          LOG("[wire] refresh not acknowledged, waiting for a new link");
          wire = WIRE_IDLE;
          state = 0;
          end_live(LIVE_NO);
          wait_next_link = 1;
          carplay_refresh = REFRESH_NO_ACK;
          looked = now - 250;
          continue;
        }
        wire = WIRE_IDLE;
        carplay_refresh = REFRESH_OFF;
        if (ending || !wanted || !full || handoff_pending || !available_now()) { looked = now - 250; continue; }
        if (unplug_in_wait) {
          LOG("[session] disconnected while awaiting screen acknowledgement");
          state = 0;
          end_live(LIVE_NO);
          wait_from = GetTickCount(); late_reply = 1; looked = now - 250;
          continue;
        }
        LOGE("[car] given up after %u tries", tries); int how = tries > 3 ? LIVE_NO_PICTURE : LIVE_NO_ANSWER; armed = wanted = 0; state = 0; end_live(how); continue; }
      check_camera_owner = camera_return == RETURN_STARTING;
      since = decoded_at = drawn_at = GetTickCount(); decoded = video_pictures;
      waiting_picture = 0;
      missing = 0; first_draw = drawn = screen_drawn; visible = 0; need_key = 1; lost = 0; given = count.pictures;
      continue;
    }
    if (!taken) continue;
    if (check_camera_owner && looked == now) {
      check_camera_owner = 0;
      /* A menu change can be coalesced with the projection reply.
       * Withdraw if the car has already reclaimed the surface before
       * the stream started, even if the menu looks unchanged. */
      if (camera_return == RETURN_STARTING && carplay_live == LIVE_ASKED &&
          is.owner == OWNER_CAR && is.stream_known && !is.stream) {
        LOG("[session] car reclaimed screen during camera handback");
        carplay_park();
        state = taken = 0;
        end_live(LIVE_NO);
        continue;
      }
    }
    int was_short = mismatch;
    read_ring(now);
    if (wire == WIRE_WATCH && was_short && native_source() && need_key) {
      wire = WIRE_ORIGINAL_KEY;
      since = now;
      LOG("[native] corrected source, waiting for a separate key frame");
    } else if (wire == WIRE_WATCH && (native_source() || (mismatch && source_shape != SHORT_SOURCE)))
      wire = WIRE_IDLE;
    if (wire == WIRE_FRAMES || wire == WIRE_ORIGINAL_KEY) {
      if (native_source() && !need_key) {
        if (wire == WIRE_FRAMES) LOG("[wire] received native SPS and key frame after refresh");
        else LOG("[wire] received delayed key frame in original stream");
        /* The SPS may have arrived seconds before the first IDR.
         * Pre-IDR packets never reached the decoder. */
        since = decoded_at = drawn_at = now;
        given = count.pictures;
        wire = WIRE_IDLE;
        carplay_refresh = REFRESH_OFF;
      } else if (lost || video_failed || now - since >= WIRE_FRAMES_MS) {
        if (wire == WIRE_FRAMES) LOG("[wire] no usable native key frame after refresh");
        else LOG("[wire] no usable key frame after same-stream update");
        wire = WIRE_IDLE;
        state = 0;
        u32 last_source = source_shape;
        int has_profile = native_source();
        end_live(LIVE_NO);
        carplay_refresh = REFRESH_OFF;
        if (wanted && connected) {
          /* Keep the prepared profile for the next attachment even
           * if the new stream was completely silent. */
          if (has_profile) carplay_refresh = REFRESH_NO_KEY;
          else if (!last_source || last_source == ((FULL_W << 16) | FULL_H))
            carplay_refresh = REFRESH_EMPTY;
          else source_shape = last_source;
          wait_next_link = 1;
        }
        continue;
      } else {
        process_touch(1);
        continue;
      }
    }
    if (was_short && !mismatch && native_source()) {
      /* Frames discarded while the source was short never entered the
       * decoder. Start its first-frame watchdog with the corrected SPS. */
      since = decoded_at = drawn_at = now;
      given = count.pictures;
      LOG("[native] corrected source, waiting for fresh native frame");
    }

    if (mismatch) {
      /* Never render a short feed or replay gestures across a change. */
      process_touch(1);
      if (input_rect.addr || thread_rect.addr) restore_touches();
      visible = 0;
      /* Foreground entry or service readiness may lag the first handshake. Allow one
       * longer window for a corrected native SPS on that same feed,
       * without looping, stretching, or forwarding input to a short feed. */
      u32 grace = restarted_service || retry_decode == RETRY_ENTRY ? 5000u : NATIVE_WAIT_MS;
      if (wire == WIRE_WATCH) grace = WIRE_WATCH_MS;
      if (now - mismatch_since >= grace || lost || video_failed) {
        restarted_service = 0;
        u32 last_source = source_shape;
        if (wire == WIRE_WATCH && !lost && !video_failed && !wire_used &&
            last_source == SHORT_SOURCE && carplay_size == 1 && full && wanted &&
            armed && !ending && connected && taken && is.status == said &&
            is.owner == OWNER_PHONE && is.stream_known && is.stream && carplay_priority_clear()) {
          wire_used = 1;
          LOG("[wire] still 748x480, releasing projection for one refresh");
          carplay_refresh = REFRESH_BUSY;
          state = 0;
          end_live(LIVE_ASKED);
          wire_at = GetTickCount();
          wire = WIRE_RELEASE;
          wait_next_link = 1;
          continue;
        }
        wire = WIRE_IDLE;
        LOG("[native] no native frame, releasing current session");
        state = 0;
        end_live(LIVE_NO);
        if (wanted && connected && last_source && last_source != ((FULL_W<<16) | FULL_H)) {
          source_shape = last_source;
          wait_next_link = 1;
        } else if (wanted) {
          carplay_show(0, 0);
          carplay_live = LIVE_NO_PICTURE;
        }
      }
      continue;
    }
    if (video_pictures != decoded) {
      /* A long sleep or a static source is not a stalled renderer. */
      if (now - decoded_at >= 500) drawn_at = now;
      decoded = video_pictures; decoded_at = now; given = count.pictures;
      if (carplay_live != LIVE_YES && native_source()) {
        restarted_service = 0;
        if (carplay_live == LIVE_STALE) {
          LOG("[session] fresh video after quiet period");
          first_draw = screen_drawn;
          visible = 0;
        }
        drawn_at = now; process_touch(1); carplay_live = LIVE_YES;
      }
      if (native_source() && now - since > 1500) retry_decode = 0;
      if (now - since > 20000) tries = 0;
    }
    if (screen_drawn != drawn) {
      drawn = screen_drawn; drawn_at = now; confirmed_packets = count.pictures;
      visible = 1;
      if (native_source() && carplay_live == LIVE_YES) {
        opening_attach = 0;
        prior_native = 1;
        camera_request_at = 0;
        if (starting_camera(camera_return)) finish_camera_start();
      }
    }
    int gpu_wait = screen_recovering();
    if (gpu_wait) {
      /* No queued press from a frozen frame can survive the handback. */
      visible = 0; first_draw = screen_drawn; process_touch(1);
    }
    /* A missing context or delayed Qt callback is not an ownership
     * failure. Keep the current authorized stream, but revoke input until
     * an actual draw. The renderer alone can retire a held GPU reader. */
    if (!gpu_wait && carplay_live == LIVE_YES && now - drawn_at >= 2500 && now - decoded_at < 500 &&
        available_now() && screen_drawn == drawn && !screen_recovering() && visible) {
      LOG("[screen] awaiting renderer on current surface");
      visible = 0; first_draw = drawn; process_touch(1);
    }
    /* A healthy, already presented list needs no traffic. After a
     * confirmed layout change allow a new frame first. If none arrives,
     * re-present the exact last acknowledged output once on that layout.
     * A new packet, session, interrupted draw or lost owner disqualifies it.
     * Never synthesize a phone tap to get out of the wait. */
    int valid_view = connected && taken && wanted && visible && is.stream_known && is.stream &&
                     is.status == said && is.owner == OWNER_PHONE && native_source() &&
                     (mode == SURFACE_FULL || mode == SURFACE_TILE) && !gpu_wait;
    int presented = screen_presented() && !video_waiting();
    if (!valid_view || carplay_live != LIVE_YES || presented) waiting_picture = 0;
    else if (!waiting_picture || waiting_epoch != touch_epoch) {
      waiting_epoch = touch_epoch;
      waiting_picture = 1; repainted = 0; wait_picture_at = now;
    } else if (!repainted && now - wait_picture_at >= 900 && now - came >= 900 &&
               now - decoded_at >= 900 && confirmed_packets == count.pictures &&
               looked == now && carplay_drawable() && !lost && !need_key &&
               waiting_epoch == touch_epoch && video_repaint_still()) {
      repainted = 1;
      LOG("[session] revalidating static picture on confirmed layout");
    }
    if (carplay_live == LIVE_YES && is.stream && now - came >= STALE_MS &&
        now - decoded_at >= STALE_MS && !transient && !gpu_wait &&
        !(valid_view && (presented || (waiting_picture && now - wait_picture_at < STALE_MS)))) {
      LOG("[session] no fresh video, suppressing stale input");
      visible = 0; first_draw = screen_drawn; touch_epoch++;
      carplay_live = LIVE_STALE;
      process_touch(1);
      if (input_rect.addr || thread_rect.addr) restore_touches();
    }
    static u32 observed_epoch;
    if (!full || observed_epoch != touch_epoch) {
      observed_epoch = touch_epoch;
      process_touch(1);
      if (!full && (input_rect.addr || thread_rect.addr)) restore_touches();
    }
    if (full && !gpu_wait && !reconnect_request && carplay_live != LIVE_STALE && native_source() && native_view(carplay_x, carplay_y, area_w, area_h) && !screen_failed()) {
      /* Native 1:1 only. The HMI origin is top-left, unlike GL. */
      const u32 a[4] = { (u32)carplay_x, (u32)carplay_y, (u32)area_w, (u32)area_h };
      /* Prepare geometry before the first draw. Never forward touches until
       * a frame from this session actually reached the renderer. */
      if ((looked == now || !visible || !input_rect.addr) && is.input && word(STATUS) == said) place_touches(a);
      if (carplay_live == LIVE_YES)
        process_touch(!visible || screen_drawn == first_draw || !screen_presented() || video_waiting() ||
                      (!is.stream && now - decoded_at >= 120));
    }
    if (now - reported > (now - since < 20000 ? 1000u : 10000u)) {
      reported = now;
      LOGD("[ring] %u pictures, %u kB, the largest %u; decoded %u, drawn %u; used %u, %u kept from the unit's player; %u MB free", count.pictures, count.bytes >> 10, count.most, video_pictures, screen_drawn, ring->used, gate.hidden, free_memory());
    }
    if (video_failed) {
      state = 0;
      if (retry_decode && full && wanted && connected && !video_blocked() && !screen_failed()) {
        /* One attempt following a confirmed launch, handback or link loss. The next open still
         * requires video_prepare() to confirm the previous drain. */
        if (retry_decode == RETRY_ENTRY) LOG("[entry] retry first decoder once");
        else LOG("[session] retry decoder once after reconnect");
        retry_decode = 0;
        end_live(LIVE_ASKED);
        retired_at = GetTickCount(); settling = 1;
      } else {
        armed = wanted = 0;
        end_live(LIVE_NO_DECODER);
      }
      continue;
    }
    if (is.owner == OWNER_CAR && decoded_at != since && now - since > 1500) { LOG("[car] the phone has given the screen back"); armed = wanted = 0; state = 0; end_live(LIVE_NO); continue; }
    /* Debounce a stale stream flag during a layout change. Actual
     * disconnect, handoff and fatal decode errors have already taken priority.
     * No timeout for a still image while the stream is reported active. */
    int flagged = decoded_at != since && !is.stream && is.owner == OWNER_PHONE;
    if (flagged && !missing) {
      missing = 1; missing_at = now;
      LOG("[session] stream flag down, source %dx%d", carplay_w, carplay_h);
    } else if (!flagged && missing) {
      LOG("[session] stream returned in %u ms", now - missing_at);
      missing = 0;
    }
    int stream_gone = missing && now - missing_at >= STREAM_GRACE_MS &&
                      now - came >= STREAM_GRACE_MS && now - decoded_at >= STREAM_GRACE_MS;
    /* it begins anew where a key picture is needed: the phone sends one only at the start */
    /* Returning to an already running stream may miss its only IDR.
     * Only shorten the first retry with evidence of sustained delta
     * packets. Never tear down a quiet, previously decoded stream. */
    int missed_key = (prior_native || (wire == WIRE_WATCH && !source_shape)) &&
                     tries == 1 && need_key && decoded_at == since &&
                     full && wanted && connected && is.stream && is.owner == OWNER_PHONE &&
                     is.status == said && count.pictures - given > 20 && now - since >= 1500;
    const char *why = lost ? "a piece is missing" : stream_gone ? "the stream has ended, though nobody else wants the screen" :
        gpu_wait ? 0 : missed_key ? "missing key frame after return" :
        decoded_at == since && now - since > 12000 ? "no picture came" :
        count.pictures - given > 20 && now - decoded_at > 3000 ? "pictures come, but none can be decoded" : 0;
    if (why) {
      LOGE("[car] once more: %s; the last picture came %u ms ago, %u MB free", why, now - came, free_memory());
      carplay_live = LIVE_ASKED; process_touch(1); video_stop(); give_back();
      changed = GetTickCount(); carplay_w = carplay_h = 0; source_shape = 0; after_timestamp = 0; need_key = 1;
    }
  }
  return 0;
}

/* ---- fingers. DiPO.exe gets all touches itself, keeps the last 60 of them, and passes on those of one finger: which, the menu tells it, by the
 * number of the finger and the time from when it counts. We take both from what it keeps. ---- */
typedef struct { u32 finger, time, down, x, y; } touch;

/* IPILib needs its one IPI_ExternalInterface in the process and does not look whether it is there; without it the program ends at the first tap. */
static int (*finger_call(void))(BYTE, const u32 *, u32)
{
  static u32 room[512];                                /* 0x600 bytes are enough for it */
  HANDLE ipi = dll_load("IPILib.dll");
  void *(*have)(void) = dll_function(ipi, "?GetInstance@IPI_ExternalInterface@@KAPAV1@XZ");
  void (*make)(void *) = dll_function(ipi, "??_FIPI_ExternalInterface@@QAAXXZ");
  int (*name)(BYTE, const u32 *, u32) = dll_function(ipi, "?NotifyTouchEvent@IPI_DiPO@@SA?AW4IPI_RESULT@@EPAKK@Z");
  if (!have || !make || !name) return 0;
  log_sync();
  if (!have()) make(room);
  LOG("[touch] IPILib's object: %x", (u32)have());
  return have() ? name : 0;
}

/* The times are the lowest 16 bits of the unit's clock and begin anew every 65.5 seconds: here they are made whole. Compared as they
 * are, no touch arrives any more after that. */
static u32 whole(u32 time) { u32 now = GetTickCount() + 1000; return now - (u16)(now - time); }
static int apart(u32 a, u32 b) { int d = (int)(a - b); return d < 0 ? -d : d; }

/* A touch is passed on when the page says that it was pressed. The unit does not tell the page of every swipe, so one that begins on the
 * picture is passed on without that; a tap is not, as it may be meant for something of the unit's over the picture. */
/* Serialise input with screen transitions. No second thread can keep a stale handle. */
static void process_touch(int reset)
{
  static touch t[64];
  static int (*name_finger)(BYTE, const u32 *, u32);
  static int done, waits, tried;
  static u32 named_at, polled;
  static touch retired;
  static int fence, reopening = 1;
  if (reset) { reopening = 1; done = presses; waits = 0; return; }
  u32 k[4] = { 0 }, thread, now = GetTickCount();
  if (now - polled < 8) return;
  if (now - polled > 1500) reopening = 1;
  polled = now;
  int n = 0, i, from = -1;
  if (!tried) { name_finger = finger_call(); tried = 1; }
  if (!name_finger || !is.input || !taken || !full || !wanted || ending || screen_failed()) return;
  int pressed = done != presses;
  thread = word(is.input + 8);
  if (!thread || !peek(thread + 0x100, k, 16) || k[0] ||
      k[3] - k[2] > sizeof t || (k[3] - k[2]) % sizeof(touch) ||
      (k[3] != k[2] && !peek(k[2], t, k[3] - k[2]))) {
    reopening = 1; done = presses; waits = 0; return;
  }
  n = (int)((k[3] - k[2]) / sizeof(touch));
  /* Find the actual start before testing its age. A timestamp cut in the
   * middle of a contact would turn the tail into a second, valid swipe. */
  for (i = n - 1; i >= 0; i--) {
    if (t[i].finger != t[n - 1].finger) continue;
    if (t[i].down) from = i;
    else if (i != n - 1) break;
  }
  /* Snapshot the queue on handback. Follow its last retired record as
   * older entries fall off the front. A 16-bit clock wrap cannot make a
   * retained contact new again. Keep retiring a held finger until release.
   * A full FIFO (60 records) may already have lost the original down. */
  if (fence > n) fence = n;
  while (fence > 0 && memcmp(&retired, &t[fence - 1], sizeof retired)) fence--;
  /* A real first-frame tap can arrive before this first poll. Require
   * both a new HMI press and an origin at or after the confirmed draw.
   * Even then, no part of a previously retired gesture is eligible. */
  int resumed = reopening;
  reopening = 0;
  if ((resumed && (!pressed || from < 0 || (int)(whole(t[from].time) - screen_drawn_at) < 0)) ||
      (from >= 0 && (from < fence || (!from && n >= 60) ||
                     (int)(now - whole(t[from].time)) > 1500))) {
    fence = n;
    if (n) retired = t[n - 1];
    done = presses; waits = 0; return;
  }
  int swipe = 0;
  if (from >= 0 && !pressed && now - named_at > 100) {       /* until then DiPO.exe may still have what was just passed on */
    const touch *f = &t[from];
    for (i = from + 1; i < n; i++) if (t[i].finger == f->finger && t[i].down && apart(t[i].x, f->x) + apart(t[i].y, f->y) > 24) swipe = 1;
    /* what is outside the picture is kept as "up, in its corner": this one came in from there */
    if (from && !f[-1].down && f[-1].x == (u32)carplay_x && f[-1].y == (u32)carplay_y && whole(f->time) - whole(f[-1].time) < 60) swipe = 0;
  }
  /* Reject a stale origin or a point at the exclusive right/bottom edge.
   * The existing event transport receives no rescaled finger coordinates. */
  if (from >= 0 && (t[from].x - (u32)carplay_x >= FULL_W ||
                    t[from].y - (u32)carplay_y >= FULL_H)) {
    done = presses; waits = 0; fence = n; retired = t[n - 1]; return;
  }
  if (from < 0 || (!pressed && !swipe)) {
    if (pressed && ++waits > 50) {
      LOGD("[touch] a press that DiPO.exe does not have; %d kept, the last one %u ms ago, clock %u", n, n ? now - whole(t[n - 1].time) : 0, now);
      done = presses; waits = 0;
    }
    return;
  }
  fence = n; retired = t[n - 1]; named_at = now; done = presses; waits = 0;
  if (word(STATUS) != said || word(INPUT) != is.input || !word(is.input + 0x38) ||
      word(is.screen + 0x1C) != OWNER_PHONE || ending || !full || !wanted || !screen_presented() || video_waiting()) return;
  /* shortcut: of a touch during which the 16 bits begin anew, what came after that and before this call is left out; matters once in thousands */
  int e = name_finger(1, &t[from].finger, t[from].time);
  LOGD("[touch] finger %u from %u at %u,%u: %d; %d kept%s", t[from].finger, t[from].time, t[from].x, t[from].y, e, n, swipe ? "; a swipe that the page was not told of" : "");
}

static int started;
void carplay_start(void)
{
  started = thread_start("carplay", worker, 0, 128 * 1024, 249) != 0;
  if (!started) carplay_link = LINK_CLOSED;
}
void carplay_resize(void) { if (full && carplay_link > 0 && carplay_live != LIVE_PAUSED && !ending && !screen_failed() && !video_blocked()) { armed = 1; new_size = 1; } }
void carplay_show(int on, int initial)
{
  if (on && (!full || carplay_live == LIVE_PAUSED || ending || screen_failed() || video_blocked())) return;
  opening_attach = on && initial;
  if (opening_attach && carplay_live < LIVE_NO) grant_retry = RETRY_ENTRY;
  media_entry = on && starting_on_media();
  if (!on) {
    full_history = 0;
    departed_at = camera_request_at = 0;
    camera_return = RETURN_NONE;
    armed = new_size = grant_retry = reconnect_request = 0;
  }
  wanted = on;
}
void carplay_granted(int camera)
{
  if (!full || carplay_link != LINK_PHONE || !carplay_priority_clear() ||
      ending || screen_failed() || video_blocked()) return;
  camera_request_at = 0;
  media_entry = opening_attach = 0;
  camera_return = camera ? RETURN_STARTING : RETURN_NONE;
  grant_at = GetTickCount();
  grant_retry = RETRY_HANDOFF;
  wanted = 1;
}
int carplay_enter(void)
{
  if (!full || wanted || !carplay_entry_clear()) return 0;
  /* Set the profile request before the worker sees the playback request.
   * It still waits for a phone, fresh SPS and IDR, and a real first draw. */
  grant_retry = carplay_link == LINK_PHONE ? RETRY_ATTACHED : RETRY_ENTRY;
  carplay_resize();
  if (!full || !armed || ending || carplay_live == LIVE_PAUSED) {
    grant_retry = 0;
    return 0;
  }
  media_entry = starting_on_media();
  opening_attach = 1;
  wanted = 1;
  return 1;
}
void carplay_reconnect(void)
{
  unsigned id = projection_id;
  if (wanted && full && !ending && carplay_link == LINK_PHONE &&
      (carplay_live == LIVE_YES || carplay_live == LIVE_STALE) &&
      !screen_failed() && !video_blocked()) reconnect_request = id;
}
int carplay_drawable(void)
{
  int mode = surface;
  return native_source() && carplay_link == LINK_PHONE &&
         ((mode == SURFACE_FULL && full && native_view(carplay_x,carplay_y,area_w,area_h)) ||
          mode == SURFACE_TILE) && wanted && !ending &&
         !screen_failed() && !reconnect_request && carplay_live == LIVE_YES;
}
int carplay_wanted(void) { return wanted && !ending; }
/* Stop this projection. Retain only an already prepared size profile, so
 * the next physical link can negotiate native video before its UI grant.
 * This never prepares a size or requests playback in the background. */
void carplay_park(void)
{
  full_history = media_entry = opening_attach = 0;
  departed_at = camera_request_at = 0;
  wanted = 0;
  camera_return = RETURN_NONE;
  new_size = grant_retry = reconnect_request = 0;
}
void carplay_manual_full(void)
{
  full_history = 0;
  departed_at = camera_request_at = 0;
  camera_return = RETURN_NONE;
}
int carplay_resume_camera(int mode)
{
  if (camera_return != RETURN_READY || mode != surface ||
      (mode != SURFACE_TILE && (mode != SURFACE_FULL || !full || wanted))) return 0;
  u32 elapsed = GetTickCount() - released_at;
  if (elapsed < return_delay || elapsed >= CAMERA_HIDDEN_MS || !carplay_priority_clear() ||
      carplay_link != LINK_PHONE ||
      carplay_live != LIVE_NO || !armed || ending || screen_failed() || video_blocked()) return 0;
  int expected = RETURN_READY;
  if (!__c11_atomic_compare_exchange_strong(&camera_return, &expected, RETURN_NONE,
                                           __ATOMIC_SEQ_CST, __ATOMIC_SEQ_CST)) return 0;
  if (mode == SURFACE_TILE) {
    carplay_park();
    camera_request_at = GetTickCount();
  }
  return 1;
}
void carplay_surface(int mode, int x, int y, int width, int height, int retain)
{
  if (mode == SURFACE_FULL && !native_view(x, y, width, height)) mode = SURFACE_OFF;
  if (surface == mode && (mode != SURFACE_FULL ||
      (carplay_x == x && carplay_y == y && area_w == width && area_h == height))) return;
  if (full && mode != SURFACE_FULL) {
    /* A shrink may precede the camera event. Once full view is gone,
     * only the ordinary brief notification skew can qualify it. */
    if (wanted && armed && carplay_link == LINK_PHONE) {
      u32 now = GetTickCount();
      int live = carplay_live == LIVE_YES && native_source();
      if (live && screen_drawn != first_draw) full_history = now;
      if (starting_camera(camera_return) || (live && recent(now, full_history, STALE_MS)))
        departed_at = now;
    }
  }
  /* Repeating an identical grant invalidates the display and input, but
   * does not erase the last full presentation on this connection. Keep
   * its timestamp unchanged until an actual new draw. */
  if (mode == SURFACE_OFF || mode == SURFACE_TILE ||
      (mode == SURFACE_FULL && (surface != SURFACE_MOVING || !from_full ||
       carplay_x != x || carplay_y != y || area_w != width || area_h != height)))
    full_history = 0;
  /* A delayed tile can follow a camera release on the retained full
   * layout. Only the first paired transition before video starts qualifies.
   * Never re-request a grant the HMI already supplied on our request. */
  if (mode == SURFACE_TILE && surface == SURFACE_MOVING && from_full &&
      camera_return == RETURN_IN_PLACE && carplay_live != LIVE_YES &&
      recent(GetTickCount(), released_at, CAMERA_SKEW_MS) && wanted && armed &&
      carplay_link == LINK_PHONE && carplay_priority_clear() && !ending) {
    int expected = RETURN_IN_PLACE;
    if (__c11_atomic_compare_exchange_strong(&camera_return, &expected, RETURN_READY,
                                             __ATOMIC_SEQ_CST, __ATOMIC_SEQ_CST)) {
      wanted = 0;
      LOG("[session] camera release followed by a delayed tile");
    }
  }
  /* Will alone may be followed by the same authorized full layout.
   * Retire this handback only when the window actually leaves it. */
  if (mode == SURFACE_OFF || mode == SURFACE_TILE) finish_camera_start();
  if (mode == SURFACE_MOVING) { moving_since = GetTickCount(); from_full = full; }
  full = 0;
  reconnect_request = 0;
  if (mode == SURFACE_FULL) {
    carplay_x = x; carplay_y = y; area_w = width; area_h = height;
    /* Window geometry can briefly revert while the camera still owns
     * the display. The worker alone completes a paused handback. */
    if (camera_return == RETURN_READY && wanted) camera_return = RETURN_NONE;
    departed_at = 0;
    first_draw = screen_drawn;
  }
  surface = mode;
  touch_epoch++;
  if (mode == SURFACE_FULL) full = 1;
  if (mode == SURFACE_OFF || mode == SURFACE_TILE) opening_attach = 0;
  if (mode == SURFACE_OFF || (mode == SURFACE_TILE && carplay_live != LIVE_YES)) {
    if (camera_return == RETURN_READY && mode == SURFACE_OFF && !retain) {
      carplay_show(0, 0);
    } else if (camera_return == RETURN_NONE) {
      if (retain) {
        /* Park immediately, but keep the bounded correlation token.
         * Explicit cancel, disconnect and other priority UI clear it. */
        wanted = 0;
        new_size = grant_retry = reconnect_request = 0;
      }
      else carplay_show(0, 0);
    }
  }
}
void carplay_press(void) { if (full && !video_waiting() && !screen_recovering() && carplay_drawable() && screen_drawn != first_draw && screen_presented()) presses++; }
void carplay_end(void)
{
  if (!started) return;
  ending = 1;
  for (int i = 0; i < 500 && ending != 2; i++) Sleep(20);
  if (ending != 2) LOGE("[car] cleanup incomplete after 10 seconds");
}
