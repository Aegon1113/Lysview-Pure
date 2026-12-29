/* Upstream: https://github.com/Lystic317/lysviewv2.0/blob/3d4481ffd7759bb0c4a5098dffde387fb5875c3f/view/log.c
 * Logging via aaayd/SensusMirror.
 * Lysview Pure, modified 2026-12-29: Track incomplete writes and rotate only application logs.
 * See SOURCES.md and NOTICE.txt for authors and licenses.
 */
/* log.c - the log. A line goes into memory and a thread takes it to the disk five times a second, so writing one costs no time
 * where it is written. Every run has a file of its own in data\out, and only the last ones are kept. Nothing private belongs into a line.
 * From SensusMirror. */
#include "unit.h"

#define ROOM (512 * 1024u)
#define FILE_MOST (6u * 1024 * 1024)                   /* then only what matters, and nothing after twice that */
#define RUNS 3
const wchar_t *g_data;
wchar_t g_out[300];
static lock lk;
static char *mem;
static u32 put_at, got_at, lost, written;
static _Atomic u32 on_disk;
static _Atomic int io_failed;
static wchar_t file[340];
static _Atomic(HANDLE) out = INVALID_HANDLE_VALUE;
static int started;
static HANDLE wake;
static int worker;

void log_line(int level, const char *f, ...)
{
  char t[1100];
  u32 now = GetTickCount();
  va_list ap;
  if (!started) return;
  int n = fmt(t, sizeof t, "%5d.%03d %s ", now / 1000, now % 1000, level == LOG_ERROR ? "ERROR" : level == LOG_INFO ? "     " : "    .");
  va_start(ap, f);
  n += fmt_v(t + n, (int)sizeof t - n - 2, f, ap);
  va_end(ap);
  t[n] = 0;
  lock_in(&lk);
  if ((level != LOG_DETAIL || written < FILE_MOST) && written < 2 * FILE_MOST) {
    t[n++] = '\r'; t[n++] = '\n';
    if (ROOM - (put_at - got_at) < (u32)n) lost++;
    else for (int i = 0; i < n; i++) mem[(put_at + (u32)i) % ROOM] = t[i];
    if (ROOM - (put_at - got_at) >= (u32)n) put_at += (u32)n;
  }
  lock_out(&lk);
}

/* Only the log thread advances this transaction. A short write resumes
 * at the first unwritten byte. A failed flush retries the flush alone.
 * Keep the ring reserved until the whole batch is durable. */
static int to_disk(void)
{
  static char piece[16384 + 160];
  static u32 size, sent, lines, failures;
  if (out == INVALID_HANDLE_VALUE) {
    out = CreateFileW(file, GENERIC_WRITE, FILE_SHARE_READ, 0, CREATE_NEW, FILE_ATTRIBUTE_NORMAL, 0);
    if (out == INVALID_HANDLE_VALUE) goto failed;
  }
  for (;;) {
    if (!size) {
      lock_in(&lk);
      if (lost) {
        size = (u32)fmt(piece, 80, "ERROR [log] %u lines lost here: too many at once\r\n", lost);
        lost = 0;
      }
      if (failures) {
        size += (u32)fmt(piece + size, 80, "ERROR [log] %u disk attempts failed before recovery\r\n", failures);
        failures = 0;
      }
      lines = put_at - got_at;
      if (lines > 16384) lines = 16384;
      for (u32 i = 0; i < lines; i++) piece[size + i] = mem[(got_at + i) % ROOM];
      while (lines && piece[size + lines - 1] != '\n') lines--;
      lock_out(&lk);
      size += lines;
      if (!size) return 1;
    }
    if (sent < size) {
      DWORD put = 0;
      int ok = WriteFile(out, piece + sent, size - sent, &put, 0);
      if (put > size - sent) goto failed;
      sent += put;
      if (!ok || sent < size) goto failed;
    }
    if (!FlushFileBuffers(out)) goto failed;
    lock_in(&lk);
    written += size;
    got_at += lines;
    on_disk = got_at;
    lock_out(&lk);
    sent = size = 0;
    io_failed = 0;
  }
failed:
  failures++;
  io_failed = 1;
  return 0;
}

/* a crash: written straight to the file, as there may be no later. The addresses are counted from ihu_main, whose place is in the log. */
static LONG on_crash(void **info)
{
  static int count;
  static char t[900];
  const DWORD *r = info[0], *c = info[1];              /* EXCEPTION_RECORD; CONTEXT: flags, r0 to r12, sp, lr, pc, psr */
  DWORD put;
  if (count++ > 5 || out == INVALID_HANDLE_VALUE) return 0;
  int n = fmt(t, sizeof t, "\r\nERROR [crash] code %x at %x, address %x %x\r\n", r[0], r[3], r[4] ? r[5] : 0, r[4] > 1 ? r[6] : 0);
  for (int i = 1; i <= 17; i++) n += fmt(t + n, (int)sizeof t - n, "%s=%x ", i == 14 ? "sp" : i == 15 ? "lr" : i == 16 ? "pc" : i == 17 ? "psr" : i > 10 ? "r1+" : "r", c[i]);
  n += fmt(t + n, (int)sizeof t - n, "\r\nthis program's ihu_main is at %x; stack:", (u32)ihu_main);
  if (c[14] && !(c[14] & 3)) for (int i = 0; i < 24 && ((c[14] + 4u * (u32)i) & 0xFFF || !i); i++) n += fmt(t + n, (int)sizeof t - n, " %x", ((const DWORD *)c[14])[i]);
  n += fmt(t + n, (int)sizeof t - n, "\r\n");
  WriteFile(out, t, (DWORD)n, &put, 0);
  FlushFileBuffers(out);
  return 0;                                            /* EXCEPTION_CONTINUE_SEARCH */
}

static DWORD log_thread(void *unused)
{
  (void)unused;
  touch_stack(6);
  for (;;) {
    if (!to_disk()) { Sleep(500); continue; }
    if (!wake || WaitForSingleObject(wake, 200) == 0xffffffffu) Sleep(200);
  }
  return 0;
}

static int number_of(const wchar_t *name)              /* "view-0012.log" -> 12, anything else -1 */
{
  int n = 0;
  for (int i = 0; i < 5; i++) if (name[i] != L"view-"[i]) return -1;
  for (int i = 5; i < 9; i++) { if (name[i] < '0' || name[i] > '9') return -1; n = n * 10 + name[i] - '0'; }
  for (int i = 0; i < 5; i++) if (name[9+i] != L".log"[i]) return -1;
  return n;
}

/* A wrapped series can contain 9999 together with 0001..0003. Count
 * these as consecutive runs, retaining only previous application logs. */
static int run_number(int n, int wrapped)
{
  return wrapped && n > 0 && n <= RUNS ? n + 9999 : n;
}

void log_start(void)
{
  WIN32_FIND_DATAW r;
  int last = 0, low = 0, wrapped = 0;
  lock_init(&lk);
  mem = ihu_alloc(ROOM);
  wsprintfW(g_out, L"%sout", g_data);
  CreateDirectoryW(g_out, 0);
  wsprintfW(file, L"%s\\*", g_out);
  for (int pass = 0; pass < 2; pass++) {
    HANDLE h = FindFirstFileW(file, &r);
    if (h == INVALID_HANDLE_VALUE) break;
    do {
      int n = number_of(r.cFileName);
      if (r.dwFileAttributes & FILE_ATTRIBUTE_DIRECTORY) continue;
      if (!pass) {
        if (n > last) last = n;
        if (n > low && n <= RUNS) low = n;
      } else n = run_number(n, wrapped);
      if (pass && n >= 0 && n <= last - RUNS && !(r.dwFileAttributes & FILE_ATTRIBUTE_DIRECTORY)) {      /* old logs */
        wsprintfW(file, L"%s\\%s", g_out, r.cFileName);
        DeleteFileW(file);
      }
    } while (FindNextFileW(h, &r));
    FindClose(h);
    if (!pass && last == 9999 && low) {
      wrapped = 1;
      last = run_number(low, wrapped);
    }
  }
  /* Never truncate a previous run if cleanup failed or a directory
   * occupies the intended name. Bound probing even on a faulty disk. */
  for (int i = 0; i < 16; i++) {
    last = last % 9999 + 1;
    wsprintfW(file, L"%s\\view-%04d.log", g_out, last);
    if (GetFileAttributesW(file) == INVALID_FILE_ATTRIBUTES) break;
  }
  out = CreateFileW(file, GENERIC_WRITE, FILE_SHARE_READ, 0, CREATE_NEW, FILE_ATTRIBUTE_NORMAL, 0);
  io_failed = out == INVALID_HANDLE_VALUE;
  started = mem != 0;
  HANDLE core = LoadLibraryW(L"coredll.dll");
  void *(*fast)(void *, const void *, size_t) = core ? GetProcAddressW(core, L"memcpy") : 0;
  void *(*handler)(DWORD, void *) = core ? GetProcAddressW(core, L"AddVectoredExceptionHandler") : 0;
  if (fast) copy_fast = fast;
  if (handler) handler(1, on_crash);
  WORD t[8] = { 0 };
  GetLocalTime(t);
  LOG("[log] run %d, %04d-%02d-%02d %02d:%02d:%02d by the unit's clock; the numbers in front are seconds since the unit started", last, t[0], t[1], t[3], t[4], t[5], t[6]);
}
void log_run(void)
{
  if (!started) return;
  wake = CreateEventW(0, 0, 0, 0);
  worker = thread_start("log", log_thread, 0, 0, 251) != 0;
}

void log_sync(void)
{
  if (!worker) return;
  lock_in(&lk);
  u32 to = put_at;
  lock_out(&lk);
  u32 t = GetTickCount();
  if (wake) SetEvent(wake);
  while (!io_failed && (int)(on_disk - to) < 0 && GetTickCount() - t < 1000) Sleep(2);
}

/* ---- small things that need the log ---- */
__attribute__((noinline)) void touch_stack(int pages)
{
  char page[3800];
  page[0] = page[3799] = (char)pages;
  __asm__ volatile("" : : "r"(page) : "memory");       /* or the compiler keeps only the two bytes */
  if (pages > 1) touch_stack(pages - 1);
  __asm__ volatile("" : : "r"(page) : "memory");       /* not a tail call */
}

void *(*copy_fast)(void *, const void *, size_t) = memcpy;

HANDLE thread_start(const char *name, DWORD (*fn)(void *), void *arg, DWORD stack, int priority)
{
  DWORD id = 0;
  HANDLE th = CreateThread(0, stack, fn, arg, stack ? 0x10000 /* STACK_SIZE_PARAM_IS_A_RESERVATION */ : 0, &id);
  if (!th) { LOGE("[thread] %s cannot be started, error %u", name, GetLastError()); return 0; }
  static int (*set)(HANDLE, int);
  if (!set) { HANDLE core = LoadLibraryW(L"coredll.dll"); if (core) set = GetProcAddressW(core, L"CeSetThreadPriority"); }
  int ok = priority != 251 && set ? set(th, priority) : 1;
  LOGD("[thread] %s: %x, priority %d%s", name, id, priority, ok ? "" : " refused");
  return th;
}

HANDLE dll_load(const char *name)
{
  wchar_t w[80];
  int i = 0;
  for (; name[i] && i < 79; i++) w[i] = (wchar_t)name[i];
  w[i] = 0;
  HANDLE h = LoadLibraryW(w);
  if (h) LOGD("[dll] %s loaded", name); else LOGE("[dll] %s cannot be loaded, error %u", name, GetLastError());
  return h;
}

void *dll_function(HANDLE dll, const char *name)
{
  wchar_t w[220];
  int i = 0;
  if (!dll) return 0;
  for (; name[i] && i < 219; i++) w[i] = (wchar_t)name[i];
  w[i] = 0;
  void *p = GetProcAddressW(dll, w);
  if (!p) LOGE("[dll] there is no %s", name);
  return p;
}
