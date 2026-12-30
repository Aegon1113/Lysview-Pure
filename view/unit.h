/* Upstream: https://github.com/Lystic317/lysviewv2.0/blob/3d4481ffd7759bb0c4a5098dffde387fb5875c3f/view/unit.h
 * Lysview Pure, modified 2026-12-30: Share grant and GPU lease status across the presentation threads.
 * See SOURCES.md and NOTICE.txt for authors and licenses.
 */
/* unit.h - what the files of Lysview share. Everything here is C; the window is C++ (shell.cpp). */
#pragma once
#include <ihu/ihu.h>
#include "util.h"
#define SHARED_ATOMIC _Atomic
#ifdef __cplusplus
extern "C" {
#endif

/* ---- log.c ---- */
enum { LOG_ERROR, LOG_INFO, LOG_DETAIL };
void log_start(void);                                  /* data\out\view-NNNN.log */
void log_run(void);                                    /* the thread that writes it */
void log_sync(void);                                   /* waits until everything is on the disk: before a step that may end badly */
void log_line(int level, const char *f, ...);          /* from any thread, never waits for the disk */
#define LOGE(...) log_line(LOG_ERROR, __VA_ARGS__)
#define LOG(...) log_line(LOG_INFO, __VA_ARGS__)
#define LOGD(...) log_line(LOG_DETAIL, __VA_ARGS__)
extern const wchar_t *g_data;                          /* "...\0x000000EB\data\" */
extern wchar_t g_out[300];                             /* "...\0x000000EB\data\out" */
extern wchar_t g_base[260];                            /* "...\0x000000EB\" */

typedef struct { int cs[8]; } lock;                    /* CRITICAL_SECTION */
#define lock_init(l) InitializeCriticalSection(l)
#define lock_in(l) EnterCriticalSection(l)
#define lock_out(l) LeaveCriticalSection(l)
HANDLE thread_start(const char *name, DWORD (*fn)(void *), void *arg, DWORD stack, int priority);     /* 251: normal; smaller is more urgent */
void *dll_function(HANDLE dll, const char *name);      /* with a line in the log if it is not there */
HANDLE dll_load(const char *name);
extern void *(*copy_fast)(void *, const void *, size_t);    /* the unit's own memcpy */
void touch_stack(int pages);                           /* before a function with large frames runs on a thread */

/* ---- carplay.c ---- */
enum { FULL_X = 10, FULL_Y = 56, FULL_W = 748, FULL_H = 856 };       /* the place an app gets in full view */
/* Display pixels after SPS cropping, never the block grid or the stride. */
static inline int native_frame(int width, int height) { return width == FULL_W && height == FULL_H; }
static inline int native_view(int x, int y, int width, int height)
{
  return native_frame(width, height) && x >= 0 && y >= 0 && x <= 768-FULL_W && y <= 1024-FULL_H;
}
enum { LINK_DIRTY = -3, LINK_OTHER, LINK_CLOSED, LINK_NONE, LINK_READY, LINK_PHONE };
enum { LIVE_STALE = -5, LIVE_NO_DECODER = -4, LIVE_NO_PICTURE, LIVE_NO_ANSWER, LIVE_NO_RING, LIVE_NO, LIVE_ASKED, LIVE_YES, LIVE_PAUSED };
extern SHARED_ATOMIC int carplay_link;                      /* the unit's CarPlay program: not the one we know, cannot be reached, not found yet, there, there with an iPhone */
extern SHARED_ATOMIC int carplay_size;                      /* 0: the unit's own; 1: ours from the next connection on; 2: ours; 3: the unit's own from the next connection on */
extern SHARED_ATOMIC int carplay_live;                      /* below 0: why it ended */
enum { REFRESH_OFF, REFRESH_BUSY, REFRESH_EMPTY, REFRESH_NO_KEY, REFRESH_CANCELLED, REFRESH_NO_ACK };
extern SHARED_ATOMIC int carplay_refresh;  /* UI only. Never a video or touch grant. */
extern SHARED_ATOMIC int carplay_w, carplay_h;      /* decoded source size, never the display size */
unsigned carplay_source(void); /* actual SPS dimensions, high 16 bits = width */
void carplay_start(void);
void carplay_resize(void);                             /* the full size, for the next iPhone that connects; explicit opt-in only */
void carplay_show(int on, int initial);                             /* it is shown whenever the app is in full view, until 0 or until it fails */
enum { SURFACE_OFF, SURFACE_MOVING, SURFACE_TILE, SURFACE_FULL };
void carplay_surface(int mode, int x, int y, int width, int height, int retain);
void carplay_park(void);
void carplay_granted(int camera);
int carplay_wanted(void);
int carplay_priority_clear(void);
int carplay_entry_clear(void);
int carplay_enter(void);
void carplay_reconnect(void);
void carplay_manual_full(void);
int carplay_resume_camera(int mode);  /* consume once on an authorized layout */
int carplay_drawable(void);
void carplay_press(void);                              /* a finger has come down on the picture */
void carplay_end(void);                                /* before the program ends: the unit's own size again */

void set_start_codes(u8 *p, u32 n);                    /* in place of each unit's length */
/* ---- video.c ---- */
extern SHARED_ATOMIC int video_failed;                      /* 1: the decoder cannot be had */
extern SHARED_ATOMIC unsigned video_pictures;               /* how many have been decoded */
void video_start(int width, int height, int crop_x, int crop_y, int crop_w, int crop_h);     /* a new stream */
/* Swap an owned packet for an idle allocation. No pointers into the shared
 * ring or the component's private buffers may be queued. The prefix ends
 * at the first picture slice, or equals n for a packet without slices. */
void video_push(u8 **p, u32 *capacity, u32 n, u32 ts, u32 prefix, int idr);
int video_room(void);                                  /* how many more video_push takes now */
void video_stop(void);
int video_drained(void);
int video_blocked(void);
int video_prepare(void);
void video_wait_stopped(void);
/* A nonzero stride means an OMX buffer is leased through video_done().
 * Never read the pixels after returning the lease. */
const u8 *video_take(const u8 **uv, int *w, int *h, int *fresh, u32 *session, int *stride, int *rows);
void video_done(void);
void video_layout_changed(int leaving);
int video_repaint_still(void);
extern SHARED_ATOMIC u32 video_queued_at;        /* oldest unclaimed output, zero when acquired */
int video_waiting(void);
extern SHARED_ATOMIC unsigned video_repaints;  /* separate from actual decoder output */
enum { DIRECT_SLOW_MS = 750, DIRECT_TIMEOUT_MS = 7000 };
int screen_recovering(void);
int screen_timed_out(void);
int screen_direct(void);
int video_current(u32 session);

/* ---- screen.c ---- */
int screen_start(void);
int screen_failed(void);                               /* terminal for this process, including Qt hookup failures */
void screen_fail(void);
void screen_place(int x, int y, int w, int h, int tile);
void screen_draw(void);
void screen_quiet(void);
int screen_retry_due(u32 queued, u32 pictures);                        /* GUI beat, no driver calls */
int screen_presented(void);                           /* current layout and decoder have a confirmed picture */
extern SHARED_ATOMIC unsigned screen_drawn;
extern SHARED_ATOMIC u32 screen_drawn_at;


#ifdef __cplusplus
}
#endif
