/* Upstream: https://github.com/Lystic317/lysviewv2.0/blob/3d4481ffd7759bb0c4a5098dffde387fb5875c3f/view/unit.h
 * Lysview Pure, modified 2026-12-28: Expose video lifecycle, rendering failure and handoff state to the view.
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
enum { LINK_DIRTY = -3, LINK_OTHER, LINK_CLOSED, LINK_NONE, LINK_READY, LINK_PHONE };
enum { LIVE_NO_DECODER = -4, LIVE_NO_PICTURE, LIVE_NO_ANSWER, LIVE_NO_RING, LIVE_NO, LIVE_ASKED, LIVE_YES, LIVE_PAUSED };
extern SHARED_ATOMIC int carplay_link;                      /* the unit's CarPlay program: not the one we know, cannot be reached, not found yet, there, there with an iPhone */
extern SHARED_ATOMIC int carplay_size;                      /* 0: the unit's own; 1: ours from the next connection on; 2: ours; 3: the unit's own from the next connection on */
extern SHARED_ATOMIC int carplay_live;                      /* below 0: why it ended */
extern SHARED_ATOMIC int carplay_x, carplay_y, carplay_w, carplay_h;      /* where the picture is. carplay_w 0: there is none */
void carplay_start(void);
void carplay_resize(void);                             /* the full size, for the next iPhone that connects; explicit opt-in only */
void carplay_show(int on);                             /* it is shown whenever the app is in full view, until 0 or until it fails */
void carplay_full(int on);                             /* whether the app is in full view */
int carplay_drawable(void);
void carplay_press(void);                              /* a finger has come down on the picture */
void carplay_end(void);                                /* before the program ends: the unit's own size again */

void set_start_codes(u8 *p, u32 n);                    /* in place of each unit's length */
/* ---- video.c ---- */
extern SHARED_ATOMIC int video_failed;                      /* 1: the decoder cannot be had */
extern SHARED_ATOMIC unsigned video_pictures;               /* how many have been decoded */
void video_start(int width, int height, int crop_x, int crop_y, int crop_w, int crop_h);     /* a new stream */
void video_push(const u8 *p, u32 n, u32 ts, int config);
int video_room(void);                                  /* how many more video_push takes now */
void video_stop(void);
int video_drained(void);
int video_blocked(void);
int video_prepare(void);
void video_wait_stopped(void);
/* the newest picture: planes of w x h bytes and w/2 x h/2 pairs; 0: none. Drawing thread only; it stays valid until the next call. */
const u8 *video_take(const u8 **uv, int *w, int *h, int *fresh, u32 *session);
int video_current(u32 session);

/* ---- screen.c ---- */
int screen_start(void);
int screen_failed(void);                               /* terminal for this process, including Qt hookup failures */
void screen_fail(void);
void screen_place(int x, int y, int w, int h);
void screen_draw(void);
extern SHARED_ATOMIC unsigned screen_drawn;


#ifdef __cplusplus
}
#endif
