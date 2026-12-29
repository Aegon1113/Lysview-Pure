"""Desktop GLES check of the actual shader text, without IHU EGL extensions."""
import ctypes as C, os, re, ast, sys
from pathlib import Path
libs=Path(os.environ.get('ANGLE_LIBS','/Applications/Visual Studio Code.app/Contents/Frameworks/Electron Framework.framework/Versions/A/Libraries'))
E=C.CDLL(str(libs/'libEGL.dylib'))
G=C.CDLL(str(libs/'libGLESv2.dylib'))
P=C.c_void_p
I=C.c_int
def arr(*a):return (I*len(a))(*a)
def fn(d,n,r,*types):
 f=getattr(d,n);f.restype=r;f.argtypes=types;return f
init=fn(E,'eglInitialize',I,P,P,P)
get=fn(E,'eglGetPlatformDisplay',P,I,P,P)
for kind in [0x3489,0x3450]:
 d=get(0x3202,None,(C.c_ssize_t*3)(0x3203,kind,0x3038))
 if d and init(d,None,None):break
else:raise RuntimeError('No EGL display')
cfg=P();count=I()
assert fn(E,'eglChooseConfig',I,P,P,P,I,P)(d,arr(0x3033,1,0x3040,4,0x3024,8,0x3023,8,0x3022,8,0x3021,8,0x3038),C.byref(cfg),1,C.byref(count)) and count.value
surface=fn(E,'eglCreatePbufferSurface',P,P,P,P)(d,cfg,arr(0x3057,748,0x3056,856,0x3038))
ctx=fn(E,'eglCreateContext',P,P,P,P,P)(d,cfg,None,arr(0x3098,2,0x3038))
assert ctx and surface and fn(E,'eglMakeCurrent',I,P,P,P,P)(d,surface,surface,ctx)
print(fn(G,'glGetString',C.c_char_p,I)(0x1f01))
def source(name,path='view/screen.c'):
 s=Path(path).read_text().split('char '+name+'[] =',1)[1].split('";',1)[0]+'"'
 return ''.join(ast.literal_eval(x) for x in re.findall(r'"[^"]*"',s)).encode()
def shader(t,s):
 o=G.glCreateShader(t);G.glShaderSource(o,1,C.byref(C.c_char_p(s)),None);G.glCompileShader(o)
 ok=I();G.glGetShaderiv(o,0x8b81,C.byref(ok))
 if not ok.value:
  log=C.create_string_buffer(2000);G.glGetShaderInfoLog(o,2000,None,log);raise ValueError(log.value)
 return o
def program(fs):
 p=G.glCreateProgram();G.glAttachShader(p,shader(0x8b31,source('vertex_text')));G.glAttachShader(p,shader(0x8b30,fs))
 G.glBindAttribLocation(p,0,b'p');G.glLinkProgram(p);ok=I();G.glGetProgramiv(p,0x8b82,C.byref(ok));assert ok.value
 return p
W,H,CODED_W,CODED_H=748,856,752,864
def render(order,height,y,uv,stride=768):
 rows=len(y)//stride
 assert 0<height<=H and rows==CODED_H and stride>=CODED_W
 assert len(y)==stride*rows and len(uv)==stride*(rows//2)
 packed=order in ('rgba','bgra')
 assert not packed or stride==768  # native-pixmap shader packs 192 groups per row
 f=b'#define ORDER '+order.encode()+b'\n'+source('packed_shader','view/direct.h') if packed else source('fragment_text')
 p=program(f);G.glUseProgram(p)
 def uni(name):return G.glGetUniformLocation(p,name.encode())
 def pair(name,x,y):G.glUniform2fv(uni(name),1,(C.c_float*2)(x,y))
 def tex(k,format,w,h,data):
  n=I();G.glGenTextures(1,C.byref(n));G.glActiveTexture(0x84c0+k);G.glBindTexture(0xde1,n)
  for param in (0x2800,0x2801):G.glTexParameteri(0xde1,param,0x2600 if packed else 0x2601)
  for param in (0x2802,0x2803):G.glTexParameteri(0xde1,param,0x812f)
  G.glTexImage2D(0xde1,0,format,w,h,0,format,0x1401,bytes(data))
  assert G.glGetError()==0
 G.glUniform1i(uni('y'),0)
 if packed:
  b=bytearray(y+uv)
  if order=='bgra':b[::4],b[2::4]=b[2::4],b[::4]
  tex(0,0x1908,192,rows*3//2,b);pair('dims',W,H);pair('raster',rows,rows*3//2)
 else:
  G.glUniform1i(uni('c'),1)
  tw=stride if order=='upload-stride' else W
  tex(0,0x1909,tw,H,b''.join(y[i*stride:i*stride+tw] for i in range(H)))
  tex(1,0x190a,tw//2,H//2,b''.join(uv[i*stride:i*stride+tw] for i in range(H//2)))
 pair('crop',1 if packed else W/tw,height/H)
 v=(C.c_float*8)(-1,-1,1,-1,-1,1,1,1)
 G.glClear(0x4000)  # transparent black, so a previous render cannot fill missing rows
 G.glViewport(0,0,748,height);G.glEnableVertexAttribArray(0);G.glVertexAttribPointer(0,2,0x1406,0,0,v);G.glDrawArrays(5,0,4)
 dst=C.create_string_buffer(748*height*4);G.glReadPixels(0,0,748,height,0x1908,0x1401,dst)
 assert not G.glGetError()
 print(order,height,'compiled and rendered')
 return dst.raw
y=bytes(32+(x//7+row//6+x%4*9)%164 for row in range(864) for x in range(768))
uv=bytes(85+(row//8+x//13+x%2*36)%88 for row in range(432) for x in range(768))
full=render('upload',856,y,uv)
assert len(set(full))>100
for h in (856,397):
 for order in ('rgba','bgra','upload-stride'):
  actual=render(order,h,y,uv)
  assert len(actual)==W*h*4
  err=max(abs(a-b) for a,b in zip(actual,full[:W*h*4]))
  print('maximum channel difference from reference',err)
  assert err<=3
assert render('upload',397,y,uv)==full[:748*397*4]
print('PASS: full and bottom crop')

# Independent top-down reference. Adjacent rows and columns differ, and
# the four corners have unique levels to detect any crop or flip.
rows=[bytearray(45+(x*53+r*79+(x//91)*(r//157))%157 for x in range(W)) for r in range(H)]
rows[0][0],rows[0][-1],rows[-1][0],rows[-1][-1]=42,97,160,216
gray=bytes(max(0,min(255,round((y-16)*255/219))) for y in range(256))
reference=[line.translate(gray) for line in rows]
def native_check(order,stride):
 # Different sentinel values in coded padding and stride slack make an
 # accidental read beyond the 748x856 clean aperture visible as a seam.
 y=b''.join(bytes(row)+bytes(CODED_W-W)+b'\xff'*(stride-CODED_W) for row in rows)
 y+=bytes((CODED_H-H)*stride)
 uv=(b'\x80'*W+b'\xff'*(CODED_W-W)+bytes(stride-CODED_W))*(H//2)
 uv+=bytes((CODED_H-H)*stride//2)
 pixels=render(order,H,y,uv,stride)
 assert len(pixels)==W*H*4 and min(pixels[3::4])==255
 errors=[]
 for top,line in enumerate(reference):
  start=(H-1-top)*W*4  # glReadPixels returns bottom row first
  scan=pixels[start:start+W*4]
  error=max(abs(value-ref) for channel in range(3) for value,ref in zip(scan[channel::4],line))
  if error>3:
   x=next(x for x in range(W) if any(abs(c-line[x])>3 for c in scan[4*x:4*x+3]))
   raise AssertionError((order,stride,'x,y',x,top,'RGB',list(scan[4*x:4*x+3]),'expected',line[x]))
  errors.append(error)
 print(order,'stride',stride,'native 748x856, coded 752x864, all pixels and corners checked,',
       'first/last row errors',errors[0],errors[-1],'peak error',max(errors))

native_check('upload',CODED_W)
for order in ('upload','rgba','bgra','upload-stride'):
 native_check(order,768)
print('PASS: native 748x856, 1:1 orientation and padding exclusion')
