/* Upstream: https://github.com/Lystic317/lysviewv2.0/blob/3d4481ffd7759bb0c4a5098dffde387fb5875c3f/view/screen.c
 * Rendering via aaayd/SensusAuto.
 * Lysview Pure, modified 2026-12-30: Preserve Qt state and reuse renderer objects on camera handback.
 * See SOURCES.md and NOTICE.txt for authors and licenses.
 */
/* screen.c - the iPhone's picture, two OpenGL ES 2 textures (brightness, and colour in pairs), drawn over Qt's own drawing.
 *
 * It runs inside Qt's afterRendering signal, with Qt's context current, and leaves every setting as it was. The
 * functions are looked up in the library that the unit's Qt itself uses. None that takes a float is called: the
 * unit's libraries want those in other registers than this compiler puts them. From SensusAuto. */
#include "unit.h"

enum {
  TRIANGLE_STRIP = 5, UNSIGNED_BYTE = 0x1401, FLOAT = 0x1406, RGBA = 0x1908, LUMINANCE = 0x1909, LUMINANCE_ALPHA = 0x190A, TEXTURE_2D = 0x0DE1, LINEAR = 0x2601, CLAMP = 0x812F,
  MAG = 0x2800, MIN = 0x2801, WRAP_S = 0x2802, WRAP_T = 0x2803, BLEND = 0x0BE2, DEPTH = 0x0B71, SCISSOR = 0x0C11, CULL = 0x0B44,
  STENCIL = 0x0B90, VIEWPORT = 0x0BA2, PROGRAM = 0x8B8D, ARRAY_BUFFER = 0x8892, ARRAY_BINDING = 0x8894, TEXTURE0 = 0x84C0,
  ACTIVE = 0x84E0, TEX_BINDING = 0x8069, ATTRIB_ENABLED = 0x8622, FRAGMENT = 0x8B30, VERTEX = 0x8B31, COMPILED = 0x8B81, LINKED = 0x8B82,
  ALIGNMENT = 0x0CF5, COLOR_MASK = 0x0C23, COVERAGE = 0x80A0, ALPHA_COVERAGE = 0x809E,
  ATTRIB_SIZE = 0x8623, ATTRIB_STRIDE = 0x8624, ATTRIB_TYPE = 0x8625, ATTRIB_NORMALIZED = 0x886A,
  ATTRIB_POINTER = 0x8645, ATTRIB_BUFFER = 0x889F, WINDOW_H = 1024,
  GL_VER = 0x1F02, EXTENSIONS = 0x1F03, SAMPLER_BINDING = 0x8919, DISCARD = 0x8C89,
  PACK_BUFFER = 0x88EB, UNPACK_BUFFER = 0x88EC, PACK_BINDING = 0x88ED, UNPACK_BINDING = 0x88EF,
  PACK_LENGTH = 0x0D02, PACK_ROWS = 0x0D03, PACK_PIXELS = 0x0D04,
  UNPACK_LENGTH = 0x0CF2, UNPACK_ROWS = 0x0CF3, UNPACK_PIXELS = 0x0CF4
};

#define GL(X) \
  X(const char *, GetString, (unsigned)) \
  X(unsigned, CreateShader, (unsigned)) X(void, ShaderSource, (unsigned, int, const char *const *, const int *)) \
  X(void, CompileShader, (unsigned)) X(void, GetShaderiv, (unsigned, unsigned, int *)) X(void, GetShaderInfoLog, (unsigned, int, int *, char *)) \
  X(unsigned, CreateProgram, (void)) X(void, AttachShader, (unsigned, unsigned)) X(void, BindAttribLocation, (unsigned, unsigned, const char *)) \
  X(void, LinkProgram, (unsigned)) X(void, GetProgramiv, (unsigned, unsigned, int *)) X(void, UseProgram, (unsigned)) \
  X(int, GetUniformLocation, (unsigned, const char *)) X(void, Uniform1i, (int, int)) X(void, Uniform2fv, (int, int, const float *)) \
  X(void, GenTextures, (int, unsigned *)) X(void, BindTexture, (unsigned, unsigned)) X(void, ActiveTexture, (unsigned)) \
  X(void, TexParameteri, (unsigned, unsigned, int)) X(void, PixelStorei, (unsigned, int)) \
  X(void, TexImage2D, (unsigned, int, int, int, int, int, unsigned, unsigned, const void *)) \
  X(void, TexSubImage2D, (unsigned, int, int, int, int, int, unsigned, unsigned, const void *)) \
  X(void, Viewport, (int, int, int, int)) X(void, GetIntegerv, (unsigned, int *)) X(unsigned char, IsEnabled, (unsigned)) \
  X(void, GetBooleanv, (unsigned, unsigned char *)) X(void, ColorMask, (unsigned char, unsigned char, unsigned char, unsigned char)) \
  X(void, GetVertexAttribPointerv, (unsigned, unsigned, void **)) \
  X(void, Enable, (unsigned)) X(void, Disable, (unsigned)) X(void, BindBuffer, (unsigned, unsigned)) \
  X(void, GetVertexAttribiv, (unsigned, unsigned, int *)) X(void, EnableVertexAttribArray, (unsigned)) X(void, DisableVertexAttribArray, (unsigned)) \
  X(void, VertexAttribPointer, (unsigned, int, unsigned, unsigned char, int, const void *)) X(void, DrawArrays, (unsigned, int, int)) \
  X(unsigned char, IsProgram, (unsigned)) X(unsigned char, IsTexture, (unsigned)) \
  X(void, DeleteShader, (unsigned)) X(void, DeleteProgram, (unsigned)) X(void, DeleteTextures, (int, const unsigned *)) \
  X(unsigned, GetError, (void))
#define X(ret, name, args) static ret (*gl##name) args;
GL(X)
#undef X

static int px, py, pw, ph, ptile;
static _Atomic u32 layout_epoch;
static void direct_init(HANDLE gl);
static lock placement;
static int state;                                      /* 0 not set up, 1 ready, -1 it cannot be done */
static unsigned program, texture[2];
static int crop_location;
static int tex_w, tex_h;
static u32 texture_session;
static void *resource_context, *resource_display;
static u32 resource_epoch;
static int context_gap;
/* A Qt update request can run between EGL contexts. It is not an
 * acknowledgement. Drop input immediately, then let the normal GUI
 * beat schedule a bounded retry without touching driver state. */
static _Atomic int repaint_pending;
static u32 repaint_start, repaint_last;     /* protected by placement */
_Atomic unsigned screen_drawn;
_Atomic u32 screen_drawn_at;
static _Atomic u32 presented_session;
static _Atomic int failed;                            /* shared by the GUI, rendering and CarPlay threads */
static _Atomic u32 direct_since, upload_wait;
static void (*glBindSampler)(unsigned, unsigned);
static void (*glVertexAttribDivisor)(unsigned, unsigned);
static int es3, unpack_sub, pack_sub, pixel_buffers;

int screen_failed(void) { return failed; }
void screen_fail(void) { failed = 1; }

/* A decoder restart can change the session without moving the surface.
 * Never use the global draw count alone to authorize input. */
int screen_presented(void)
{
  u32 session = presented_session;
  u32 start = direct_since;
  if (start && GetTickCount() - start >= 64 && start == direct_since) return 0;
  return session && !repaint_pending && video_current(session) &&
         !screen_failed() && presented_session == session;
}

static void defer_draw(u32 epoch)
{
  context_gap = 1;
  lock_in(&placement);
  if (epoch == layout_epoch && !screen_failed() && !repaint_pending && carplay_drawable()) {
    repaint_start = repaint_last = GetTickCount();
    repaint_pending = 1;
  }
  lock_out(&placement);
}

int screen_retry_due(u32 queued, u32 pictures)
{
  /* A request can be coalesced away before afterRendering even runs.
   * Retry unclaimed publications on the GUI thread. Once EGL reports a
   * gap its own bounded schedule supersedes this one. Never wake a
   * healthy still page or try to render on a blocked native reader. */
  static u32 last_request, missed_pictures, queued_start, latest_at;
  if ((!repaint_pending && !queued) || direct_since || screen_failed() || !carplay_drawable()) return 0;
  lock_in(&placement);
  u32 tick = GetTickCount();
  /* Continuous playback may end on a single update during a long
   * context gap. Give the final real output its own retry budget. A
   * scheduled retry is never itself reason to extend the deadline. */
  if (queued && (queued != queued_start || missed_pictures != pictures)) {
    queued_start = queued;
    missed_pictures = pictures;
    latest_at = tick;
    if (repaint_pending) repaint_start = tick;
  }
  u32 start = repaint_pending ? repaint_start : latest_at;
  u32 age = tick - start;
  u32 last = repaint_pending ? repaint_last : last_request;
  int due = (repaint_pending || queued) && age >= 40 && age < 2250 &&
            tick - last >= (age < 480 ? 40u : 120u);
  if (due) {
    if (repaint_pending) repaint_last = tick;
    last_request = tick;
  }
  lock_out(&placement);
  return due;
}

/* A blocked import must expire even if it starves the decoder. A still
 * image without an active reader never trips this deadline. */
int screen_timed_out(void)
{
  u32 start = direct_since;
  return start && GetTickCount() - start >= DIRECT_TIMEOUT_MS && start == direct_since;
}

/* After the reader actually returns, allow the first new upload a short
 * grace period. No upload may renew the deadline of the previous lease. */
int screen_recovering(void)
{
  u32 start = direct_since;
  if (start && GetTickCount() - start >= DIRECT_SLOW_MS) return 1;
  u32 wait = upload_wait;
  return wait && GetTickCount() - wait < 1000;
}

static int gl_failed(const char *step)
{
  unsigned error = glGetError();
  if (!error) return 0;
  screen_fail();
  LOGE("[screen] %s failed, OpenGL error %u", step, error);
  return 1;
}

int screen_start(void)
{
  lock_init(&placement);
  HANDLE dll = LoadLibraryW(L"libGLESv2.dll");
  if (!dll) { screen_fail(); LOGE("[screen] libGLESv2.dll cannot be loaded, error %u", GetLastError()); return 0; }
#define X(ret, name, args) if (!(gl##name = GetProcAddressW(dll, L"gl" L## #name))) { screen_fail(); LOGE("[screen] no gl%s", #name); return 0; }
  GL(X)
#undef X
  glBindSampler = GetProcAddressW(dll, L"glBindSampler");
  glVertexAttribDivisor = GetProcAddressW(dll, L"glVertexAttribDivisor");
  direct_init(dll);
  return 1;
}

/* A timeout revokes old draws, but a new packet on this same granted
 * layout must not be discarded by a subsequent hide/show cycle. */
void screen_quiet(void)
{
  lock_in(&placement);
  presented_session = 0;
  repaint_pending = 0;
  layout_epoch++;
  lock_out(&placement);
}

void screen_place(int x, int y, int w, int h, int tile)
{
  lock_in(&placement);
  if (px != x || py != y || pw != w || ph != h || ptile != tile) {
    presented_session = 0;
    repaint_pending = 0;
    layout_epoch++;
    video_layout_changed(pw > 0 && ph > 0);
  }
  px = x; py = y; pw = w; ph = h; ptile = tile;
  lock_out(&placement);
}

static const char vertex_text[] =
  "attribute highp vec2 p; uniform highp vec2 crop; varying highp vec2 v;"
  "void main() { v = vec2((p.x * 0.5 + 0.5) * crop.x, 1.0 - (0.5 + p.y * 0.5) * crop.y); gl_Position = vec4(p, 0.0, 1.0); }";
static const char fragment_text[] =                    /* BT.601, 16 to 235 */
  /* The last visible 4:2:0 sample is at (374 - 0.5) / 374. Clamp
   * the linear chroma filter before the row padding on stride uploads. */
  "uniform sampler2D y; uniform sampler2D c; uniform highp vec2 crop; varying highp vec2 v;"
  "void main() {"
  "  mediump float l = (texture2D(y, v).r - 0.0627) * 1.1644; mediump vec2 d = texture2D(c, vec2(min(v.x, crop.x * (747.0/748.0)), v.y)).ra - 0.502;"
  "  gl_FragColor = vec4(l + 1.596 * d.y, l - 0.3918 * d.x - 0.813 * d.y, l + 2.0172 * d.x, 1.0);"
  "}";

static unsigned shader(unsigned kind, const char *text)
{
  static char why[256];
  int ok = 0;
  unsigned s = glCreateShader(kind);
  if (!s) return 0;
  glShaderSource(s, 1, &text, 0);
  glCompileShader(s);
  glGetShaderiv(s, COMPILED, &ok);
  if (!ok) { glGetShaderInfoLog(s, sizeof why, 0, why); LOGE("[screen] shader: %s", why); glDeleteShader(s); }
  return ok ? s : 0;
}

static unsigned make(const char *fragment, int packed, int *where)
{
  int ok = 0;
  unsigned v = shader(VERTEX, vertex_text), f = v ? shader(FRAGMENT, fragment) : 0;
  if (!f) { if (v) glDeleteShader(v); LOGE("[screen] a shader does not compile"); return 0; }
  unsigned p = glCreateProgram();
  if (!p) { glDeleteShader(v); glDeleteShader(f); LOGE("[screen] no shader program"); return 0; }
  glAttachShader(p, v);
  glAttachShader(p, f);
  glDeleteShader(v);                                  /* retained by the program until it is deleted */
  glDeleteShader(f);
  glBindAttribLocation(p, 0, "p");
  glLinkProgram(p);
  glGetProgramiv(p, LINKED, &ok);
  if (!ok) { glDeleteProgram(p); LOGE("[screen] the shaders do not link"); return 0; }
  int y = glGetUniformLocation(p, "y"), c = glGetUniformLocation(p, "c");
  *where = glGetUniformLocation(p, "crop");
  if (y < 0 || (!packed && c < 0) || *where < 0) { glDeleteProgram(p); LOGE("[screen] missing shader uniform"); return 0; }
  glUseProgram(p);
  glUniform1i(y, 0);
  if (!packed) glUniform1i(c, 1);
  return p;
}

/* Pixel addresses in this renderer are client memory. A row length, skip
 * offset or PBO left by Qt changes their meaning, even for a single row.
 * Only query extension state when the current context actually exposes it. */
static int extension(const char *list, const char *name)
{
  while (list && *list) {
    while (*list == ' ') list++;
    const char *p = name;
    while (*p && *list == *p) { list++; p++; }
    if (!*p && (!*list || *list == ' ')) return 1;
    while (*list && *list != ' ') list++;
  }
  return 0;
}
static void pixel_caps(void)
{
  const char *v = glGetString(GL_VER), *prefix = "OpenGL ES ";
  while (v && *prefix && *prefix == *v) { prefix++; v++; }
  es3 = v && !*prefix && *v >= '3' && *v <= '9';
  const char *ext = es3 ? 0 : glGetString(EXTENSIONS);
  unpack_sub = es3 || extension(ext, "GL_EXT_unpack_subimage");
  pack_sub = es3 || extension(ext, "GL_NV_pack_subimage");
  pixel_buffers = es3 || extension(ext, "GL_NV_pixel_buffer_object");
}
typedef struct { int length, rows, pixels, buffer; } pixel_store;
static void client_pixels(pixel_store *old, int read)
{
  if (pixel_buffers) glGetIntegerv(read ? PACK_BINDING : UNPACK_BINDING, &old->buffer);
  if (read ? pack_sub : unpack_sub) {
    glGetIntegerv(read ? PACK_LENGTH : UNPACK_LENGTH, &old->length);
    glGetIntegerv(read ? PACK_ROWS : UNPACK_ROWS, &old->rows);
    glGetIntegerv(read ? PACK_PIXELS : UNPACK_PIXELS, &old->pixels);
  }
  if (old->buffer) glBindBuffer(read ? PACK_BUFFER : UNPACK_BUFFER, 0);
  if (old->length) glPixelStorei(read ? PACK_LENGTH : UNPACK_LENGTH, 0);
  if (old->rows) glPixelStorei(read ? PACK_ROWS : UNPACK_ROWS, 0);
  if (old->pixels) glPixelStorei(read ? PACK_PIXELS : UNPACK_PIXELS, 0);
}
static void restore_pixels(const pixel_store *old, int read)
{
  if (old->length) glPixelStorei(read ? PACK_LENGTH : UNPACK_LENGTH, old->length);
  if (old->rows) glPixelStorei(read ? PACK_ROWS : UNPACK_ROWS, old->rows);
  if (old->pixels) glPixelStorei(read ? PACK_PIXELS : UNPACK_PIXELS, old->pixels);
  if (old->buffer) glBindBuffer(read ? PACK_BUFFER : UNPACK_BUFFER, (unsigned)old->buffer);
}

#include "direct.h"

/* Context handles and object names may be recycled by the driver after
 * window recreation. On a handoff verify the linked shader interfaces too,
 * even if all numeric names happen to be valid in this context. */
static int own_program(unsigned name, int crop, int dims, int raster)
{
  int linked = 0;
  if (!glIsProgram(name)) return 0;
  glGetProgramiv(name, LINKED, &linked);
  if (!linked || glGetUniformLocation(name, "crop") != crop ||
      glGetUniformLocation(name, "y") < 0) return 0;
  if (dims < 0) return glGetUniformLocation(name, "c") >= 0;
  return glGetUniformLocation(name, "dims") == dims &&
         glGetUniformLocation(name, "raster") == raster;
}

/* Qt can alternate between live, non-sharing contexts. Forgetting the
 * original names would allocate a new texture pair on every return.
 * Only the rendering callback accesses this bounded table. It contains
 * no decoder buffers, EGL images, display leases or published frames. */
typedef struct {
  void *ctx, *dpy;
  unsigned prog, y, uv, packed;
  int crop, packed_crop, dims, raster, order;
} render_objects;
enum { CONTEXT_SLOTS = 4 };
static render_objects saved[CONTEXT_SLOTS];
static int slot = -1;

static void reset_objects(void)
{
  program = texture[0] = texture[1] = texture_session = 0;
  state = tex_w = tex_h = crop_location = 0;
  direct.shader = direct.checked = direct.ambiguous = 0;
  direct.order = direct.slow = direct.width = direct.height = direct.rows = 0;
  slot = -1;
}

static int select_resources(void *ctx, void *dpy, u32 epoch)
{
  int handoff = context_gap || resource_epoch != epoch;
  resource_epoch = epoch;
  context_gap = 0;
  if (handoff) {
    /* A reused GL name proves neither the current import order nor
     * the Y/UV bindings. Revalidate on the first draw of each layout
     * or after an EGL gap, never once per steady-state frame. */
    direct.checked = direct.ambiguous = 0;
    direct.width = direct.height = direct.rows = 0;
    texture_session = 0;
  }
  if (state > 0 && resource_context == ctx && resource_display == dpy &&
      glIsProgram(program) && glIsTexture(texture[0]) && glIsTexture(texture[1]) &&
      (!handoff || (own_program(program, crop_location, -1, -1) &&
       (!direct.shader || own_program(direct.shader, direct.crop, direct.dims, direct.raster))))) return 0;
  if (state > 0 && slot >= 0) {
    saved[slot] = (render_objects){ resource_context, resource_display, program, texture[0], texture[1],
                                   direct.shader, crop_location, direct.crop, direct.dims, direct.raster, direct.order };
  }
  reset_objects();
  resource_context = ctx;
  resource_display = dpy;
  pixel_caps();
  for (int i = 0; i < CONTEXT_SLOTS; ++i) {
    const render_objects *r = &saved[i];
    if (!r->prog) { if (slot < 0) slot = i; continue; }
    if (r->ctx != ctx || r->dpy != dpy || !glIsTexture(r->y) || !glIsTexture(r->uv) ||
        !own_program(r->prog, r->crop, -1, -1) ||
        (r->packed && !own_program(r->packed, r->packed_crop, r->dims, r->raster))) continue;
    /* Force an upload or a fresh import probe before drawing again.
     * A cached object name never authorizes input or supplies a frame. */
    slot = i;
    program = r->prog; texture[0] = r->y; texture[1] = r->uv;
    crop_location = r->crop; direct.shader = r->packed;
    direct.crop = r->packed_crop; direct.dims = r->dims; direct.raster = r->raster;
    direct.order = r->order;
    state = 1;
    break;
  }
  return !state;
}

static int set_up(void)
{
  texture[0] = texture[1] = 0;
  if (!(program = make(fragment_text, 0, &crop_location))) return -1;
  glGenTextures(2, texture);
  if (!texture[0] || !texture[1]) { LOGE("[screen] no textures"); return -1; }
  for (int i = 0; i < 2; i++) {
    glBindTexture(TEXTURE_2D, texture[i]);
    glTexParameteri(TEXTURE_2D, MIN, LINEAR);
    glTexParameteri(TEXTURE_2D, MAG, LINEAR);
    glTexParameteri(TEXTURE_2D, WRAP_S, CLAMP);
    glTexParameteri(TEXTURE_2D, WRAP_T, CLAMP);
  }
  if (gl_failed("setup")) return -1;
  if (slot >= 0) LOG("[screen] set up");
  return 1;
}

static void draw_frame(int *leased)
{
  static const float corners[] = { -1, -1, 1, -1, -1, 1, 1, 1 };
  static const unsigned switches[] = { BLEND, DEPTH, SCISSOR, CULL, STENCIL, COVERAGE, ALPHA_COVERAGE, DISCARD };
  enum { NUM_SWITCHES = sizeof switches / sizeof switches[0] };
  static u32 told, slow, announced_session;
  /* video_take consumes the producer's fresh flag even on a cancelled
   * render. Track upload and presentation separately on this thread.
   * No decoder pointer or buffer lease survives a draw here. */
  static u32 pending, pending_epoch, needs_upload;
  static int frame_x, frame_y, frame_w, frame_h, frame_tile;
  int fresh = 0, x, y, w, h, cw = 0, ch = 0, view[4], prog, buffer, unit, bound, bound1, attrib;
  int align = 0, sampler0 = 0, sampler1 = 0, divisor = 0;
  pixel_store unpack = {0};
  unsigned char on[NUM_SWITCHES], mask[4] = { 1, 1, 1, 1 };
  int components, type, normalized, step, source;
  void *pointer = 0;
  const u8 *uv = 0;
  lock_in(&placement);
  x = px; y = py; w = pw; h = ph;
  int tile = ptile;
  u32 epoch = layout_epoch;
  lock_out(&placement);
  if (screen_failed() || w <= 0 || h <= 0 || !carplay_drawable()) return;
  /* A temporary gap between Qt contexts must not consume the first frame.
   * These are driver calls, so perform them outside both application locks. */
  void *ctx = direct.context ? direct.context() : 0;
  if (direct.context && !ctx) { defer_draw(epoch); return; }
  void *dpy = direct.display ? direct.display() : 0;
  if ((direct.display && !dpy) || (!direct.context && !glGetString(GL_VER))) {
    defer_draw(epoch);
    return;
  }
  u32 session = 0;
  int stride = 0, rows = 0;
  /* The UI can replace the surface while ownership is checked. Use
   * screen_place's lock order (placement then video) to preserve the
   * first fresh frame for the new surface. Never hold it over GL. */
  lock_in(&placement);
  if (epoch != layout_epoch) { lock_out(&placement); return; }
  const u8 *luma = video_take(&uv, &cw, &ch, &fresh, &session, &stride, &rows);
  lock_out(&placement);
  *leased = stride != 0;
  if (fresh && luma && session) {
    pending = session;
    pending_epoch = epoch;
    needs_upload = stride ? 0 : session;
    frame_x = x; frame_y = y; frame_w = w; frame_h = h; frame_tile = tile;
  } else if (luma && session) {
    /* An interrupted draw can resume on the same surface only. Returning
     * to the same rectangle after hiding it still needs a fresh frame. */
    if (pending_epoch != epoch ||
        frame_x != x || frame_y != y || frame_w != w || frame_h != h || frame_tile != tile) return;
  }
  u32 t = GetTickCount();
  if (stride) direct_since = t ? t : ~0u;
  /* Presentation uses visible SPS dimensions, excluding codec padding.
   * Only a home tile is allowed to scale or crop a native source. */
  if (!luma || !native_frame(cw, ch) || cw != carplay_w || ch != carplay_h ||
      (!tile && (w != cw || h != ch))) return;
  /* Width first, bottom-aligned video crop. Never draw over an OEM banner. */
  int visible = ch;
  if (tile) {
    if (h*cw < w*ch) visible = h*cw/w;
    else if (h*cw > w*ch) { int fit = w*ch/cw; y += h-fit; h = fit; }
    if (visible <= 0 || h <= 0) return;
  }
  int imported = 0, submitted = 0;
  int tw = stride ? stride : cw;

  /* Qt used this context before our callback. Do not claim a prior Qt error. */
  (void)glGetError();
  glGetIntegerv(VIEWPORT, view);
  glGetIntegerv(PROGRAM, &prog);
  glGetIntegerv(ARRAY_BINDING, &buffer);
  glGetIntegerv(ACTIVE, &unit);
  glGetBooleanv(COLOR_MASK, mask);
  glGetVertexAttribiv(0, ATTRIB_ENABLED, &attrib);
  glGetVertexAttribiv(0, ATTRIB_SIZE, &components);
  glGetVertexAttribiv(0, ATTRIB_TYPE, &type);
  glGetVertexAttribiv(0, ATTRIB_NORMALIZED, &normalized);
  glGetVertexAttribiv(0, ATTRIB_STRIDE, &step);
  glGetVertexAttribiv(0, ATTRIB_BUFFER, &source);
  glGetVertexAttribPointerv(0, ATTRIB_POINTER, &pointer);
  if (gl_failed("read state")) return;
  int first = select_resources(ctx, dpy, epoch);
  if (es3 && glVertexAttribDivisor) glGetVertexAttribiv(0, 0x88FE, &divisor);
  int switch_count = NUM_SWITCHES - !es3;
  glActiveTexture(TEXTURE0 + 1);
  glGetIntegerv(TEX_BINDING, &bound1);
  if (es3 && glBindSampler) glGetIntegerv(SAMPLER_BINDING, &sampler1);
  glActiveTexture(TEXTURE0);
  glGetIntegerv(TEX_BINDING, &bound);
  if (es3 && glBindSampler) glGetIntegerv(SAMPLER_BINDING, &sampler0);
  if (gl_failed("save state")) { glActiveTexture((unsigned)unit); return; }
  if (sampler0) glBindSampler(0, 0);
  if (sampler1) glBindSampler(1, 0);
  if (divisor) glVertexAttribDivisor(0, 0);
  /* Replace all colour channels and samples inside the assigned rectangle.
   * A partial Qt mask can leave old digits visible over a new playback bar. */
  for (int i = 0; i < switch_count; i++) if ((on[i] = glIsEnabled(switches[i]))) glDisable(switches[i]);
  int masked = !(mask[0] && mask[1] && mask[2] && mask[3]);
  if (masked) glColorMask(1, 1, 1, 1);

  if (first) state = set_up();
  if (state < 0) screen_fail();
  if (state > 0 && epoch == layout_epoch && video_current(session) && carplay_drawable()) {
    if (stride) imported = direct_open(luma, cw, ch, rows, session);
    if (imported < 0) { defer_draw(epoch); return; }
    if (screen_failed()) goto restore;
    if (!imported) {
      glUseProgram(program);
      int news = tw != tex_w || ch != tex_h || session != texture_session;
      int upload = stride || needs_upload == session;
      if (news) {
        glUniform1i(glGetUniformLocation(program, "y"), 0);
        glUniform1i(glGetUniformLocation(program, "c"), 1);
      }
      if (news || upload) {
        client_pixels(&unpack, 0);
        glGetIntegerv(ALIGNMENT, &align);
        if (align != 1) glPixelStorei(ALIGNMENT, 1);
        if (gl_failed("prepare upload")) goto restore;
      }
      glActiveTexture(TEXTURE0 + 1);
      glBindTexture(TEXTURE_2D, texture[1]);
      if (news) glTexImage2D(TEXTURE_2D, 0, LUMINANCE_ALPHA, tw / 2, ch / 2, 0, LUMINANCE_ALPHA, UNSIGNED_BYTE, uv);
      else if (upload) glTexSubImage2D(TEXTURE_2D, 0, 0, 0, tw / 2, ch / 2, LUMINANCE_ALPHA, UNSIGNED_BYTE, uv);
      glActiveTexture(TEXTURE0);
      glBindTexture(TEXTURE_2D, texture[0]);
      if (news) glTexImage2D(TEXTURE_2D, 0, LUMINANCE, tw, ch, 0, LUMINANCE, UNSIGNED_BYTE, luma);
      else if (upload) glTexSubImage2D(TEXTURE_2D, 0, 0, 0, tw, ch, LUMINANCE, UNSIGNED_BYTE, luma);
      if (gl_failed("upload")) goto restore;
      needs_upload = 0;
      texture_session = session;
      if (news) { tex_w = tw; tex_h = ch; LOG("[screen] textures of %dx%d", tw, ch); }
    }
    const float crop[] = { imported ? 1.f : (float)cw / (float)tw, (float)visible / (float)ch };
    glUniform2fv(imported ? direct.crop : crop_location, 1, crop);
    /* main.cpp fixes this window at 768 x 1024. Qt's last viewport may be
     * only a subpass; its height is not the height of the window. */
    glViewport(x, WINDOW_H - y - h, w, h);
    glBindBuffer(ARRAY_BUFFER, 0);
    glEnableVertexAttribArray(0);
    glVertexAttribPointer(0, 2, FLOAT, 0, 0, corners);
    if (gl_failed("prepare draw")) goto restore;
    if (epoch == layout_epoch && carplay_drawable() && video_current(session)) {
      glDrawArrays(TRIANGLE_STRIP, 0, 4);
      if (gl_failed("draw")) goto restore;
      submitted = 1;
    }
  }

restore:
  if (!context_current(ctx, dpy)) {
    defer_draw(epoch);
    /* Never restore Qt state to a replacement context. An outstanding
     * native image remains quarantined until the process exits. */
    if (direct.image) {
      LOGE("[screen] context lost with a pending GPU reader");
      screen_fail();
    }
    return;
  }
  /* VertexAttribPointer captures its own array buffer, which can differ
   * from the final Qt array binding. Restore both before leaving Qt. */
  if (components && type) {
    glBindBuffer(ARRAY_BUFFER, (unsigned)source);
    glVertexAttribPointer(0, components, (unsigned)type, (unsigned char)normalized, step, pointer);
  }
  if (!attrib) glDisableVertexAttribArray(0);
  if (divisor) glVertexAttribDivisor(0, (unsigned)divisor);
  if (masked) glColorMask(mask[0], mask[1], mask[2], mask[3]);
  for (int i = 0; i < switch_count; i++) if (on[i]) glEnable(switches[i]);
  if (align > 1) glPixelStorei(ALIGNMENT, align);
  restore_pixels(&unpack, 0);
  if (sampler0) glBindSampler(0, (unsigned)sampler0);
  if (sampler1) glBindSampler(1, (unsigned)sampler1);
  glActiveTexture(TEXTURE0 + 1);
  glBindTexture(TEXTURE_2D, (unsigned)bound1);
  glActiveTexture(TEXTURE0);
  glBindTexture(TEXTURE_2D, (unsigned)bound);
  glActiveTexture((unsigned)unit);
  glBindBuffer(ARRAY_BUFFER, (unsigned)buffer);
  glUseProgram((unsigned)prog);
  glViewport(view[0], view[1], view[2], view[3]);
  if (!screen_failed()) gl_failed("restore state");
  /* Restore Qt's state while the draw is in flight. The lease, timeout
   * and display checks cover both this work and the completion barrier. */
  if (imported) {
    direct_close();
    if (GetTickCount() - t > 30) {
      if (++direct.slow >= 5) { supported = 0; LOG("[screen] slow direct rendering, reverting to upload"); }
    } else direct.slow = 0;
  }
  /* Never evict objects owned by an inactive context. Beyond the
   * cache limit use one draw's objects only, after restoring Qt and
   * retiring any import, still on the context that created them. */
  if (slot < 0 && state > 0 && !screen_failed() && !direct.image && context_current(ctx, dpy)) {
    glDeleteTextures(2, texture);
    glDeleteProgram(program);
    if (direct.shader) glDeleteProgram(direct.shader);
    reset_objects();
    gl_failed("release temporary render objects");
  }
  if (stride && GetTickCount() - t >= DIRECT_SLOW_MS) {
    /* Never publish a delayed direct draw. After a verified close,
     * re-acquire the current output on the next callback using upload.
     * Keep only a token, never the old pointer. A new output supersedes
     * this one and any session/layout change revokes it. */
    if (submitted && !direct.image && !screen_failed() && epoch == layout_epoch &&
        video_current(session) && carplay_drawable()) {
      pending = session;
      defer_draw(epoch);
    } else pending = 0;
    return;
  }
  if (!screen_failed() && submitted && epoch == layout_epoch && video_current(session) && carplay_drawable()) {
    /* A camera takeover or unplug may have happened inside glFinish.
     * Only a fresh frame from the active view may enable touch again. */
    int announce = 0;
    lock_in(&placement);
    if (epoch == layout_epoch && pending_epoch == epoch && video_current(session) &&
        !screen_failed() && carplay_drawable()) {
      if (pending == session) {
        pending = 0;
        screen_drawn_at = GetTickCount();
        screen_drawn++;
        presented_session = session;
        announce = announced_session != session;
        announced_session = session;
        upload_wait = 0;
      }
      repaint_pending = 0;
    }
    lock_out(&placement);
    if (announce) LOG("[screen] first picture drawn at %d,%d %dx%d, window %dx%d", x, y, w, h, view[2], view[3]);
  }
  t = GetTickCount() - t;
  if (t > 25) slow++;
  if (++told == 600) { LOGD("[screen] of 600 pictures %u took more than 25 ms to hand to OpenGL", slow); told = slow = 0; }
}


void screen_draw(void)
{
  /* Overlapping afterRendering callbacks must not mutate the same GL
   * bindings or release the other callback's video lease. */
  static _Atomic int drawing;
  if (__c11_atomic_exchange(&drawing, 1, __ATOMIC_ACQUIRE)) return;
  int leased = 0;
  draw_frame(&leased);
  /* If destruction failed, quarantine the reader. The decoder timeout
   * then retains the pool instead of releasing memory still bound by EGL. */
  if (leased) {
    u32 start = direct_since;
    u32 now = GetTickCount();
    if (!direct.image && start && now - start >= DIRECT_SLOW_MS) {
      supported = 0;
      upload_wait = now ? now : ~0u;
      LOG("[screen] slow direct rendering, switching to upload after GPU completion");
    }
    direct_since = 0;
    if (!direct.image) video_done();
  }
  __c11_atomic_store(&drawing, 0, __ATOMIC_RELEASE);
}
