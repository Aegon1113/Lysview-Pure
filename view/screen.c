/* Upstream: https://github.com/Lystic317/lysviewv2.0/blob/3d4481ffd7759bb0c4a5098dffde387fb5875c3f/view/screen.c
 * Rendering via aaayd/SensusAuto.
 * Lysview Pure, modified 2026-12-28: Validate graphics resources, track drawing and guard video buffer handoff.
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
  ALIGNMENT = 0x0CF5
};

#define GL(X) \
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
  X(void, Enable, (unsigned)) X(void, Disable, (unsigned)) X(void, BindBuffer, (unsigned, unsigned)) \
  X(void, GetVertexAttribiv, (unsigned, unsigned, int *)) X(void, EnableVertexAttribArray, (unsigned)) X(void, DisableVertexAttribArray, (unsigned)) \
  X(void, VertexAttribPointer, (unsigned, int, unsigned, unsigned char, int, const void *)) X(void, DrawArrays, (unsigned, int, int)) \
  X(unsigned char, IsProgram, (unsigned)) X(unsigned char, IsTexture, (unsigned)) \
  X(void, DeleteShader, (unsigned)) X(void, DeleteProgram, (unsigned)) X(void, DeleteTextures, (int, const unsigned *)) \
  X(unsigned, GetError, (void))
#define X(ret, name, args) static ret (*gl##name) args;
GL(X)
#undef X

static int px, py, pw, ph;
static lock placement;
static int state;                                      /* 0 not set up, 1 ready, -1 it cannot be done */
static unsigned program, texture[2];
static int tex_w, tex_h;
static u32 texture_session;
_Atomic unsigned screen_drawn;
static _Atomic int failed;                            /* shared by the GUI, rendering and CarPlay threads */

int screen_failed(void) { return failed; }
void screen_fail(void) { failed = 1; }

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
  return 1;
}

void screen_place(int x, int y, int w, int h)
{
  lock_in(&placement);
  px = x; py = y; pw = w; ph = h;
  lock_out(&placement);
}

static const char vertex_text[] =
  "attribute highp vec2 p; varying highp vec2 v;"
  "void main() { v = vec2(p.x * 0.5 + 0.5, 0.5 - p.y * 0.5); gl_Position = vec4(p, 0.0, 1.0); }";
static const char fragment_text[] =                    /* BT.601, 16 to 235 */
  "uniform sampler2D y; uniform sampler2D c; varying highp vec2 v;"
  "void main() {"
  "  mediump float l = (texture2D(y, v).r - 0.0627) * 1.1644; mediump vec2 d = texture2D(c, v).ra - 0.502;"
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

static unsigned make(const char *fragment)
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
  if (y < 0 || c < 0) { glDeleteProgram(p); LOGE("[screen] missing shader uniform"); return 0; }
  glUseProgram(p);
  glUniform1i(y, 0);
  glUniform1i(c, 1);
  return p;
}

static int set_up(void)
{
  texture[0] = texture[1] = 0;
  if (!(program = make(fragment_text))) return -1;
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
  LOG("[screen] set up");
  return 1;
}

void screen_draw(void)
{
  static const float corners[] = { -1, -1, 1, -1, -1, 1, 1, 1 };
  static const unsigned switches[] = { BLEND, DEPTH, SCISSOR, CULL, STENCIL };
  static u32 told, slow;
  int fresh = 0, x, y, w, h, cw = 0, ch = 0, view[4], prog, buffer, unit, bound, bound1, attrib, align;
  unsigned char on[5];
  const u8 *uv = 0;
  lock_in(&placement);
  x = px; y = py; w = pw; h = ph;
  lock_out(&placement);
  if (screen_failed() || w <= 0 || h <= 0 || !carplay_drawable()) return;
  u32 session = 0;
  const u8 *luma = video_take(&uv, &cw, &ch, &fresh, &session);
  if (!luma || cw != w || ch != h) return;
  u32 t = GetTickCount();

  /* Qt used this context before our callback. Do not claim a prior Qt error. */
  (void)glGetError();
  glGetIntegerv(VIEWPORT, view);
  glGetIntegerv(PROGRAM, &prog);
  glGetIntegerv(ARRAY_BINDING, &buffer);
  glGetIntegerv(ACTIVE, &unit);
  glGetIntegerv(ALIGNMENT, &align);
  if (gl_failed("read state")) return;
  glActiveTexture(TEXTURE0 + 1);
  glGetIntegerv(TEX_BINDING, &bound1);
  glActiveTexture(TEXTURE0);
  glGetIntegerv(TEX_BINDING, &bound);
  glGetVertexAttribiv(0, ATTRIB_ENABLED, &attrib);
  if (gl_failed("save state")) { glActiveTexture((unsigned)unit); return; }
  for (int i = 0; i < 5; i++) if ((on[i] = glIsEnabled(switches[i]))) glDisable(switches[i]);

  /* Qt may recreate the GL context while a native camera view is active.
   * Never use names from the previous context without validation. */
  if (state > 0 && texture_session != session &&
      (!glIsProgram(program) || !glIsTexture(texture[0]) || !glIsTexture(texture[1]))) {
    state = tex_w = tex_h = 0;
    LOG("[screen] rebuilding graphics resources after handoff");
  }
  int first = !state;
  if (first) state = set_up();
  if (state < 0) screen_fail();
  if (state > 0 && video_current(session) && carplay_drawable()) {
    glUseProgram(program);
    glPixelStorei(ALIGNMENT, 1);
    {
      int news = cw != tex_w || ch != tex_h;
      glActiveTexture(TEXTURE0 + 1);
      glBindTexture(TEXTURE_2D, texture[1]);
      if (news) glTexImage2D(TEXTURE_2D, 0, LUMINANCE_ALPHA, cw / 2, ch / 2, 0, LUMINANCE_ALPHA, UNSIGNED_BYTE, uv);
      else if (fresh) glTexSubImage2D(TEXTURE_2D, 0, 0, 0, cw / 2, ch / 2, LUMINANCE_ALPHA, UNSIGNED_BYTE, uv);
      glActiveTexture(TEXTURE0);
      glBindTexture(TEXTURE_2D, texture[0]);
      if (news) glTexImage2D(TEXTURE_2D, 0, LUMINANCE, cw, ch, 0, LUMINANCE, UNSIGNED_BYTE, luma);
      else if (fresh) glTexSubImage2D(TEXTURE_2D, 0, 0, 0, cw, ch, LUMINANCE, UNSIGNED_BYTE, luma);
      if (gl_failed("upload")) goto restore;
      if (news) { tex_w = cw; tex_h = ch; LOG("[screen] textures of %dx%d", cw, ch); }
    }
    texture_session = session;
    glViewport(x, view[3] - y - h, w, h);            /* OpenGL counts from the bottom */
    glBindBuffer(ARRAY_BUFFER, 0);
    glEnableVertexAttribArray(0);
    glVertexAttribPointer(0, 2, FLOAT, 0, 0, corners);
    if (gl_failed("prepare draw")) goto restore;
    if (carplay_drawable() && video_current(session)) {
      glDrawArrays(TRIANGLE_STRIP, 0, 4);
      if (gl_failed("draw")) goto restore;
      if (fresh) screen_drawn++;
      if (first) LOG("[screen] first picture drawn at %d,%d %dx%d, window %dx%d", x, y, w, h, view[2], view[3]);
    }
  }

restore:
  if (!attrib) glDisableVertexAttribArray(0);
  for (int i = 0; i < 5; i++) if (on[i]) glEnable(switches[i]);
  glPixelStorei(ALIGNMENT, align);
  glActiveTexture(TEXTURE0 + 1);
  glBindTexture(TEXTURE_2D, (unsigned)bound1);
  glActiveTexture(TEXTURE0);
  glBindTexture(TEXTURE_2D, (unsigned)bound);
  glActiveTexture((unsigned)unit);
  glBindBuffer(ARRAY_BUFFER, (unsigned)buffer);
  glUseProgram((unsigned)prog);
  glViewport(view[0], view[1], view[2], view[3]);
  if (!screen_failed()) gl_failed("restore state");
  if (screen_failed()) {
    if (program) glDeleteProgram(program);
    glDeleteTextures(2, texture);
  }
  t = GetTickCount() - t;
  if (t > 25) slow++;
  if (++told == 600) { LOGD("[screen] of 600 pictures %u took more than 25 ms to hand to OpenGL", slow); told = slow = 0; }
}
