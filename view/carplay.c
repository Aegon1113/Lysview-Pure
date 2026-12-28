/* Upstream: https://github.com/Lystic317/lysviewv2.0/blob/3d4481ffd7759bb0c4a5098dffde387fb5875c3f/view/carplay.c
 * Lysview Pure, modified 2026-12-28: Add ownership checks, guarded parameter restoration and pause/resume handling.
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

_Atomic int carplay_link, carplay_size, carplay_live, carplay_x, carplay_y, carplay_w, carplay_h;
static _Atomic int wanted, full, new_size, presses, ending, armed;      /* from the page. ending 1: the app is being closed, 2: all is put back */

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
  return !loaned(owner) && !priority_ui(word(STATUS));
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
static struct { u32 client, settings, told, screen, input, session, status, owner, stream; } is;
static int taken;
static u32 said;
static int interrupted(int suspended)
{
  if (priority_ui(is.status) || loaned(is.owner)) return 1;
  /* MEDIA is a screen, not an audio-focus notification. A deliberate start
   * there is OK. Never take it back after a call or after the user leaves us. */
  return is.status == SAID_MEDIA && wanted && full &&
         (suspended || (taken && said != SAID_MEDIA));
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
  peek(STREAM, &stream, 1); is.stream = stream;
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

static int wait_status(u32 v)                          /* a call is only noted down; its one thread for all of this comes to it later */
{
  u32 t = GetTickCount();
  for (; GetTickCount() - t < 3000; Sleep(5)) {
    u32 status = word(STATUS);
    if (!available_now()) return 0;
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
    picture = ihu_alloc(RING);
    ring = r;
    if (!picture || !ring_lock || !ring_event || !thread_start("guard", guard, 0, 0, 100)) {
      if (picture) ihu_free(picture);
      if (ring_lock) CloseHandle(ring_lock);
      if (ring_event) CloseHandle(ring_event);
      UnmapViewOfFile((void *)r);
      ring = 0; picture = 0;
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
    h264_sps s;
    char h[200];
    LOG("[ring] settings in %u bytes, units %x: %s", n, i.types, hex_text(h, sizeof h, i.sps, i.sps_bytes, 40));
    if (!h264_read_sps(&s, i.sps, i.sps_bytes) || ((s.width | s.height) & 1) || s.width > FULL_W || s.height > FULL_H) { LOGE("[ring] a picture of %dx%d cannot be shown", s.width, s.height); return; }
    if (s.width != stream_is.width || s.height != stream_is.height || !carplay_w) {
      stream_is = s;
      LOG("[ring] the phone sends %dx%d, profile %d, level %d", s.width, s.height, s.profile, s.level);
      video_start((s.width + 15) & ~15, (s.height + 15) & ~15, 0, 0, s.width, s.height);      /* whole blocks, of which the last ones are cut off */
      carplay_x = FULL_X + (FULL_W - s.width) / 2; carplay_y = FULL_Y + (FULL_H - s.height) / 2; carplay_h = s.height; carplay_w = s.width;
      need_key = 1;
    }
  }
  if (!carplay_w) return;
  if (i.types & (1u << 5)) { count.keys++; need_key = 0; }
  if (need_key) {
    /* SPS/PPS alone cannot seed prediction. Preserve configuration bytes
     * preceding a P slice, then wait for a real IDR after handoff. */
    if (i.sps || i.pps) {
      u32 bytes = i.body == ~0u ? n : i.body;
      if (bytes) video_push(picture, bytes, now, 1);
    }
    return;
  }
  video_push(picture, n, now, i.body == ~0u);          /* settings alone go in front of the next picture */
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
    copy_fast(picture, (const void *)(ring->data + from), part);
    copy_fast(picture + part, (const void *)ring->data, n - part);
    u32 next = part < n ? ((n + 3) & ~3u) - part : from + ((n + 3) & ~3u);
    if ((ring->put - at + RING) % RING < behind) { LOGE("[ring] overtaken by the writer while reading"); at = ring->put; lost = 1; break; }
    behind = (ring->put - next + RING) % RING;
    at = next;
    /* A separate PPS may itself be exactly eight bytes. Only the first
     * member of a timestamp/video pair may be skipped as a timestamp. */
    if (!after_timestamp && n == 8) after_timestamp = 1;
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

/* Only an explicit action may opt into a new resolution. No automatic boot writes. */
static void process_touch(int reset);

/* ---- the thread that does all this ---- */
static void end_live(int how)
{
  LOG("[car] end (%d): %u pictures, %u key pictures, %u kB, the largest %u bytes, emptied %u times; decoded %u, drawn %u", how, count.pictures, count.keys, count.bytes >> 10, count.most, count.freed, video_pictures, screen_drawn);
  if (gate.hidden) LOG("[ring] the unit's player: %u pictures kept from it, %u times it was faster", gate.hidden, gate.slipped);
  gate.hidden = gate.slipped = 0;
  carplay_live = how;
  process_touch(1);
  video_stop();
  give_back();
  if (!unreadable) restore_touches();
  carplay_w = 0; memset(&stream_is, 0, sizeof stream_is); memset(&count, 0, sizeof count);
}

static DWORD worker(void *unused)
{
  u32 looked = 0, listed = 0, changed = 0, since = 0, tries = 0, decoded = 0, decoded_at = 0, given = 0, reported = 0;
  int ready = 0, state = 0, suspended = 0, opened = 0, visible = 0;
  u32 drawn = 0, drawn_at = 0, last_probe = 0;
  (void)unused;
  touch_stack(8);
  for (;; Sleep(ready ? 4 : 100)) {
    u32 now = GetTickCount();
    if (ending) {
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
    if (ready && now - listed > 2000) { listed = now; programs(); }
    int go = wanted && full;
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
        close_calls(); taken = ready = opened = suspended = 0;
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
    if (!ready || unreadable) continue;
    /* Priority UI owns both rendering and input. Never reassert ownership while
     * interrupted. Discard buffered data and wait for a clean screen transition. */
    if (handoff_pending || interrupted(suspended)) {
      handoff_pending = 0;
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
      if (video_blocked()) {
        if (armed || wanted) {
          armed = wanted = new_size = 0;
          if (saved.active && !restore_sizes()) carplay_link = refused = LINK_DIRTY;
          LOGE("[car] decoder unavailable, keeping projection disabled");
        }
        continue;
      }
      if (!video_drained()) continue;
      suspended = 0; carplay_live = LIVE_NO;
      looked = now - 250;
      LOG("[car] vehicle UI released");
      continue;
    }
    if (screen_failed()) {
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
    if (!opened && saved.active && carplay_link == LINK_PHONE) opened = open_ring();
    if (!state) {
      if (!go) { if (carplay_live > 0) carplay_live = LIVE_NO; continue; }
      if (carplay_link != LINK_PHONE || new_size || !video_prepare()) continue;
      LOG("[car] CarPlay is to be shown; size %d", carplay_size);
      tries = 0; changed = now - 1000; taken = 0;
      carplay_live = LIVE_ASKED;
      if (!open_ring()) { armed = wanted = 0; end_live(LIVE_NO_RING); continue; }
      state = 1;
    }
    if (!go || carplay_link != LINK_PHONE) { LOG("[car] %s", !wanted ? "stopped" : !full ? "not in full view any more" : "the iPhone is gone"); state = 0; end_live(LIVE_NO); continue; }

    if (taken && is.status != said) {                  /* the menu shows something else: a call, the camera, a message. It has taken the screen back itself */
      LOG("[car] the menu now says %u, it said %u", is.status, said);
      taken = 0; tries = 0; changed = now;
      carplay_live = LIVE_ASKED; process_touch(1);
    }
    /* if the menu said "CarPlay" last and this page is there all the same for three seconds, that is out of date */
    if (!taken && !carplay_w && !video_drained()) {
      if (video_blocked()) { state = armed = wanted = 0; end_live(LIVE_NO_DECODER); }
      continue;
    }
    if (!taken && (is.status == SAID_MEDIA || is.status == SAID_OTHER ? now - changed > 500 : is.status == SAID_CARPLAY && now - changed > 3000)) {
      if (tries++ >= 3 || !take()) {
        if (ending || !wanted || !full || handoff_pending || !available_now()) { looked = now - 250; continue; }
        LOGE("[car] given up after %u tries", tries); int how = tries > 3 ? LIVE_NO_PICTURE : LIVE_NO_ANSWER; armed = wanted = 0; state = 0; end_live(how); continue; }
      since = decoded_at = drawn_at = GetTickCount(); decoded = video_pictures;
      first_draw = drawn = screen_drawn; visible = 0; need_key = 1; lost = 0; given = count.pictures;
      continue;
    }
    if (!taken) continue;
    read_ring(now);

    if (video_pictures != decoded) {
      /* A long sleep or a static source is not a stalled renderer. */
      if (now - decoded_at >= 500) drawn_at = now;
      decoded = video_pictures; decoded_at = now; given = count.pictures;
      if (carplay_live != LIVE_YES && carplay_w) { drawn_at = now; process_touch(1); carplay_live = LIVE_YES; }
      if (now - since > 20000) tries = 0;
    }
    if (screen_drawn != drawn) {
      drawn = screen_drawn; drawn_at = now;
      visible = 1;
    }
    if (carplay_live == LIVE_YES && now - drawn_at >= 2500 && now - decoded_at < 500 && available_now()) {
      LOGE("[screen] rendering stalled");
      screen_fail();
      continue;
    }
    if (carplay_w && !screen_failed()) {
      const u32 a[4] = { (u32)carplay_x, (u32)carplay_y, (u32)carplay_w, (u32)carplay_h };
      /* Prepare geometry before the first draw. Never forward touches until
       * a frame from this session actually reached the renderer. */
      if ((looked == now || !visible) && is.input && word(STATUS) == said) place_touches(a);
      if (carplay_live == LIVE_YES) process_touch(!visible);
    }
    if (now - reported > (now - since < 20000 ? 1000u : 10000u)) {
      reported = now;
      LOGD("[ring] %u pictures, %u kB, the largest %u; decoded %u, drawn %u; used %u, %u kept from the unit's player; %u MB free", count.pictures, count.bytes >> 10, count.most, video_pictures, screen_drawn, ring->used, gate.hidden, free_memory());
    }
    if (video_failed) { armed = wanted = 0; state = 0; end_live(LIVE_NO_DECODER); continue; }
    if (is.owner == OWNER_CAR && decoded_at != since && now - since > 1500) { LOG("[car] the phone has given the screen back"); armed = wanted = 0; state = 0; end_live(LIVE_NO); continue; }
    /* it begins anew where a key picture is needed: the phone sends one only at the start */
    const char *why = lost ? "a piece is missing" : decoded_at != since && !is.stream && is.owner == OWNER_PHONE ? "the stream has ended, though nobody else wants the screen" : decoded_at == since && now - since > 12000 ? "no picture came" : count.pictures - given > 20 && now - decoded_at > 3000 ? "pictures come, but none can be decoded" : 0;
    if (why) {
      LOGE("[car] once more: %s; the last picture came %u ms ago, %u MB free", why, now - came, free_memory());
      carplay_live = LIVE_ASKED; process_touch(1); video_stop(); give_back();
      changed = GetTickCount(); carplay_w = 0; after_timestamp = 0; need_key = 1;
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
  static u32 before, named_at, polled;
  if (reset) { before = GetTickCount() - 1; done = presses; waits = 0; return; }
  if (GetTickCount() - polled < 8) return;
  polled = GetTickCount();
  u32 k[4] = { 0 }, thread, now = GetTickCount();
  int n = 0, i, from = -1;
  if (!tried) { name_finger = finger_call(); tried = 1; }
  if (!name_finger || !is.input || !taken || !full || !wanted || ending || screen_failed()) return;
  int pressed = done != presses;
  thread = word(is.input + 8);
  if (thread && peek(thread + 0x100, k, 16) && !k[0]) {
    n = (int)(k[3] - k[2]) / (int)sizeof(touch);
    if (n < 1 || n > 64 || !peek(k[2], t, (u32)n * sizeof(touch))) n = 0;
  }
  if (k[0]) { done = presses; waits = 0; return; } /* one is being passed on, and all further ones of that number */
  for (i = n - 1; i >= 0 && t[i].finger == t[n - 1].finger && (!before || (int)(whole(t[i].time) - before) > 0); i--) {
    if (t[i].down) from = i; else if (from >= 0) break;      /* the touch before, of the same number */
  }
  if (from >= 0 && (int)(now - whole(t[from].time)) > 1500) from = -1;      /* an old one, that was not for the picture */
  int swipe = 0;
  if (from >= 0 && !pressed && now - named_at > 100) {       /* until then DiPO.exe may still have what was just passed on */
    const touch *f = &t[from];
    for (i = from + 1; i < n; i++) if (t[i].down && apart(t[i].x, f->x) + apart(t[i].y, f->y) > 24) swipe = 1;
    /* what is outside the picture is kept as "up, in its corner": this one came in from there */
    if (from && !f[-1].down && f[-1].x == (u32)carplay_x && f[-1].y == (u32)carplay_y && whole(f->time) - whole(f[-1].time) < 60) swipe = 0;
  }
  if (from < 0 || (!pressed && !swipe)) {
    if (pressed && ++waits > 50) {
      LOGD("[touch] a press that DiPO.exe does not have; %d kept, the last one %u ms ago, clock %u", n, n ? now - whole(t[n - 1].time) : 0, now);
      done = presses; waits = 0;
    }
    return;
  }
  before = whole(t[n - 1].time); named_at = now; done = presses; waits = 0;
  if (word(STATUS) != said || word(INPUT) != is.input || !word(is.input + 0x38) ||
      word(is.screen + 0x1C) != OWNER_PHONE || ending || !full || !wanted || screen_failed()) return;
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
void carplay_show(int on)
{
  if (on && (!full || carplay_live == LIVE_PAUSED || ending || screen_failed() || video_blocked())) return;
  if (!on) armed = new_size = 0;
  wanted = on;
}
int carplay_drawable(void) { return full && wanted && !ending && !screen_failed() && carplay_live == LIVE_YES; }
void carplay_full(int on) { full = on; }
void carplay_press(void) { if (carplay_drawable() && screen_drawn != first_draw) presses++; }
void carplay_end(void)
{
  if (!started) return;
  ending = 1;
  for (int i = 0; i < 500 && ending != 2; i++) Sleep(20);
  if (ending != 2) LOGE("[car] cleanup incomplete after 10 seconds");
}
