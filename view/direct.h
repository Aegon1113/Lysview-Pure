/* Lysview Pure 0.2.6, 2026-12-28. EGL native pixmap layout and packed NV12
 * approach from nis057489/Sensus-CarPlay-Core cfc112a, core/shared.c and
 * core/screen.c (GPL-2.0). Pure uses a short-lived image and a synchronous
 * completion barrier. Include only from screen.c with a current Qt GL context.
 * 2026-12-30: check EGL ownership on import and release across Qt handoffs. */
#pragma once
enum { FB = 0x8D40, FB_BINDING = 0x8CA6, READ_FB = 0x8CA8, READ_FB_BINDING = 0x8CAA,
       COLOR0 = 0x8CE0, COMPLETE = 0x8CD5,
       NEAREST = 0x2600, NATIVE_PIXMAP = 0x30B0 };
static struct {
  void *(*context)(void);
  void *(*display)(void);
  void *(*create)(void *, void *, unsigned, void *, const int *);
  unsigned (*destroy)(void *, void *);
  void (*bind)(unsigned, void *);
  void (*finish)(void);
  void (*gen)(int, unsigned *);
  void (*drop)(int, const unsigned *);
  void (*target)(unsigned, unsigned);
  void (*attach)(unsigned, unsigned, unsigned, unsigned, int);
  unsigned (*status)(unsigned);
  void (*read)(int,int,int,int,unsigned,unsigned,void *);
  unsigned shader, tex;
  void *image, *dpy, *owner;
  u32 checked;
  int order, slow, crop, dims, raster;
  int width, height, rows;
  u32 ambiguous, probe_at;
} direct;
static _Atomic int supported;
int screen_direct(void) { return supported; }

static void direct_init(HANDLE gl)
{
  HANDLE egl = LoadLibraryW(L"libEGL.dll");
  if (!egl) return;
  /* Context ownership matters for plain texture uploads as well. */
  direct.context = GetProcAddressW(egl, L"eglGetCurrentContext");
  direct.display = GetProcAddressW(egl, L"eglGetCurrentDisplay");
  void *(*resolve)(const char *) = GetProcAddressW(egl, L"eglGetProcAddress");
  if (!resolve) return;
  direct.create = resolve("eglCreateImageKHR");
  direct.destroy = resolve("eglDestroyImageKHR");
  if (!direct.display || !direct.create || !direct.destroy) return;
  direct.bind = GetProcAddressW(gl, L"glEGLImageTargetTexture2DOES");
  if (!direct.bind) direct.bind = resolve("glEGLImageTargetTexture2DOES");
  if (!direct.bind) return;
#define LOAD(field,name) if (!(direct.field = GetProcAddressW(gl, L##name))) return
  LOAD(finish,"glFinish");
  LOAD(gen,"glGenFramebuffers");
  LOAD(drop,"glDeleteFramebuffers");
  LOAD(target,"glBindFramebuffer");
  LOAD(attach,"glFramebufferTexture2D");
  LOAD(status,"glCheckFramebufferStatus");
  LOAD(read,"glReadPixels");
#undef LOAD
  supported = 1;
}

/* One texel contains four adjacent Y samples or two UV pairs. Sample the
 * centre of each group, never the padding to the right of the visible crop. */
static const char packed_shader[] =
  "precision highp float; uniform sampler2D y; uniform vec2 dims, raster;"
  "varying highp vec2 v;"
  "vec4 group4(float x,float row){"
  " return texture2D(y,vec2((floor(x/4.0)+0.5)/192.0,(row+0.5)/raster.y)).ORDER;}"
  "vec2 chroma(vec2 p){p=clamp(p,vec2(0.0),dims*0.5-1.0);"
  " vec4 s=group4(p.x*2.0,raster.x+p.y);return mod(p.x,2.0)<1.0?s.xy:s.zw;}"
  "void main(){vec2 k=min(floor(v*dims),dims-1.0);vec4 a=group4(k.x,k.y);"
  " float n=mod(k.x,4.0);float l=n<2.0?(n<1.0?a.x:a.y):(n<3.0?a.z:a.w);"
  " vec2 t=k*0.5-0.25;vec2 b=floor(t);vec2 f=fract(t);"
  " vec2 d=mix(mix(chroma(b),chroma(b+vec2(1,0)),f.x),"
  " mix(chroma(b+vec2(0,1)),chroma(b+vec2(1,1)),f.x),f.y)-0.502;"
  " l=(l-0.0627)*1.1644;"
  " gl_FragColor=vec4(l+1.596*d.y,l-0.3918*d.x-0.813*d.y,l+2.0172*d.x,1.0);}";

/* The same nine lines are used for the cheap rejection and the actual
 * readback. When R and B agree everywhere the import cannot tell the two
 * orders apart. Avoid an EGL round trip, readback and finish in that case.
 * This does not authorize an order: distinct samples still need a match. */
static int probe_line(int i, int rows, int h)
{
  /* Keep all four luma samples. Add the UV quarter points to catch
   * incomplete imports between the leading, middle and trailing lines.
   * Read back only when the direct texture needs verification. */
  const int lines[] = { 0, h/4, h/2, h-1, rows, rows+h/8, rows+h/4, rows+3*h/8, rows+h/2-1 };
  return lines[i];
}

static int distinguishable(const u8 *pixels, int rows, int h)
{
  for (int i = 0; i < 9; i++) {
    const u8 *line = pixels + probe_line(i, rows, h) * 768;
    for (int j = 0; j < 748; j += 4)
      if (line[j] != line[j+2]) return 1;
  }
  return 0;
}

/* Probe the imported image without ever rendering into decoder memory.
 * A flat first picture is inconclusive. Use normal upload for that frame. */
static int inspect_image(const u8 *pixels, int rows, int h)
{
  static u8 samples[768];
  int prev = 0, read_fb = 0, match = 3;
  unsigned fbo = 0;
  glGetIntegerv(FB_BINDING, &prev);
  if (es3) glGetIntegerv(READ_FB_BINDING, &read_fb);
  direct.gen(1, &fbo);
  if (!fbo || glGetError()) {
    if (fbo) direct.drop(1, &fbo);
    return -1;
  }
  direct.target(FB, fbo);
  if (glGetError()) match = 0;
  if (match) direct.attach(FB, COLOR0, TEXTURE_2D, direct.tex, 0);
  if (!match || direct.status(FB) != COMPLETE) match = 0;
  for (int i = 0; i < 9 && match; i++) {
    int line = probe_line(i, rows, h);
    const u8 *original = pixels + line * 768;
    direct.read(0, line, 192, 1, RGBA, UNSIGNED_BYTE, samples);
    if (glGetError()) { match = 0; break; }
    for (int j = 0; j < 748 && match; j++) {
      if (samples[j] != original[j]) match &= ~1;
      if (samples[j] != original[(j & 1) ? j : (j ^ 2)]) match &= ~2;
    }
  }
  direct.target(FB, (unsigned)prev);
  if (es3 && read_fb != prev) direct.target(READ_FB, (unsigned)read_fb);
  direct.drop(1, &fbo);
  if (!match || glGetError()) return -1;
  return match == 3 ? 0 : match;
}

static int context_current(void *ctx, void *dpy)
{
  return (!direct.display || direct.display() == dpy) &&
         (direct.context ? direct.context() == ctx : glGetString(GL_VER) != 0);
}

static int import_current(void)
{
  if (context_current(direct.owner, direct.dpy)) return 1;
  LOGE("[screen] EGL ownership changed during import");
  screen_fail();
  return 0;
}

static void direct_close(void)
{
  if (!direct.image) return;
  /* The rendering callback still owns the import. Losing the display or
   * failing to finish leaves the lease intact, even after a disconnect. */
  if (!import_current()) return;
  direct.finish(); /* OMX must not reuse memory before sampling completes. */
  if (!import_current() || gl_failed("finish direct rendering")) return;
  if (direct.tex) glDeleteTextures(1, &direct.tex);
  if (gl_failed("delete imported texture")) return;
  direct.tex = 0;
  if (!direct.destroy(direct.dpy, direct.image)) {
    /* One retry on this rendering thread while its display is still
     * current. Only a positive acknowledgement can retire this image. */
    supported = 0;
    if (!screen_failed() && import_current()) {
      LOG("[screen] retry EGL image destroy once, switching to upload");
      if (direct.destroy(direct.dpy, direct.image)) { direct.image = 0; return; }
    }
    LOGE("[screen] EGL image release failed, blocking buffer reuse");
    screen_fail();
    return;
  }
  direct.image = 0;
}

/* 1 imported, 0 use upload, -1 no longer in the context that saved Qt state. */
static int direct_open(const u8 *pixels, int w, int h, int rows, u32 session)
{
  if (!context_current(resource_context, resource_display)) return -1;
  if (!supported || w != 748 || h < 4) return 0;
  /* Flat images do not identify RGBA/BGRA. Use the upload path briefly
   * without re-probing every repaint or disabling future sessions. */
  if (direct.ambiguous == session && GetTickCount() - direct.probe_at < 200) return 0;
  int verify = direct.checked != session || !direct.shader || !glIsProgram(direct.shader);
  if (verify && !distinguishable(pixels, rows, h)) {
    direct.ambiguous = session;
    direct.probe_at = GetTickCount();
    return 0;
  }
  static const int attrs[] = { 0x30D2, 1, 0x3038 };
  u32 pixmap[] = { 192, (u32)(rows * 3 / 2), 2, (u32)pixels };
  direct.owner = resource_context;
  direct.dpy = resource_display;
  direct.image = direct.create(direct.dpy, 0, NATIVE_PIXMAP, pixmap, attrs);
  if (!direct.image) {
    if (!context_current(direct.owner, direct.dpy)) return -1;
    goto reject;
  }
  if (!import_current()) return -1;
  glActiveTexture(TEXTURE0);
  glGenTextures(1, &direct.tex);
  /* Consume the creation error even for a zero name. A stale error at
   * glFinish would incorrectly quarantine a releasable decoder buffer. */
  if (glGetError() || !direct.tex) goto reject;
  glBindTexture(TEXTURE_2D, direct.tex);
  direct.bind(TEXTURE_2D, direct.image);
  glTexParameteri(TEXTURE_2D, MIN, NEAREST);
  glTexParameteri(TEXTURE_2D, MAG, NEAREST);
  glTexParameteri(TEXTURE_2D, WRAP_S, CLAMP);
  glTexParameteri(TEXTURE_2D, WRAP_T, CLAMP);
  if (glGetError()) goto reject;
  if (verify) {
    pixel_store pack = {0};
    client_pixels(&pack, 1);
    int order = glGetError() ? -1 : inspect_image(pixels, rows, h);
    restore_pixels(&pack, 1);
    if (glGetError()) goto reject;
    if (order < 0) goto reject;
    if (!order) {
      direct.ambiguous = session;
      direct.probe_at = GetTickCount();
      direct_close(); return 0;
    }
    direct.ambiguous = 0;
    if (direct.shader && glIsProgram(direct.shader) && direct.order != order) {
      glDeleteProgram(direct.shader); direct.shader = 0;
    }
    if (!direct.shader || !glIsProgram(direct.shader)) {
      static char src[sizeof packed_shader + 32];
      fmt(src, sizeof src, "#define ORDER %s\n%s", order == 1 ? "rgba" : "bgra", packed_shader);
      direct.shader = make(src, 1, &direct.crop);
      if (glGetError() || !direct.shader) goto reject;
      direct.dims = glGetUniformLocation(direct.shader, "dims");
      direct.raster = glGetUniformLocation(direct.shader, "raster");
      direct.width = direct.height = direct.rows = 0;
      if (glGetError() || direct.dims < 0 || direct.raster < 0) goto reject;
    }
    direct.order = order;
    direct.checked = session;
    LOG("[screen] direct NV12 import verified for session %u, order %u", session, order);
  }
  glUseProgram(direct.shader);
  if (verify) glUniform1i(glGetUniformLocation(direct.shader, "y"), 0);
  if (direct.width != w || direct.height != h) {
    const float dims[2] = { (float)w, (float)h };
    glUniform2fv(direct.dims, 1, dims);
    direct.width = w; direct.height = h;
  }
  if (direct.rows != rows) {
    const float raster[2] = { (float)rows, (float)(rows * 3 / 2) };
    glUniform2fv(direct.raster, 1, raster);
    direct.rows = rows;
  }
  if (!glGetError()) return 1;
reject:
  direct_close();
  supported = 0;
  (void)glGetError();
  LOG("[screen] direct import unavailable, using texture upload");
  return 0;
}
