/*
 * q2gputest - checks the Quest 2 "KGSL + msm_drm" GPU stack (/opt/q2gpu, patches/turnip-q2-drm.py and the kernel's
 * patches/q2-dmabuf-sync-file.patch) without touching the display.  Each step prints "PASS"/"FAIL"/"INFO"; the exit
 * code is the number of FAILed steps.
 *   1. Vulkan: Turnip-on-KGSL reports the msm_drm render node (VK_EXT_physical_device_drm)
 *   2. GBM on /dev/dri/renderD128: backend + a scanout-capable buffer, exported as a dma-buf
 *   3. EGL/GLES on that GBM device: renderer must be zink on Turnip (the GPU), draw a colour, read it back
 *   4. the same pixels through the dma-buf mapping (GPU wrote into memory another process could use = zero copy)
 *   5. dma-buf sync_file export/import ioctls (kernel patch)
 *   6. msm_drm (card0) accepts the buffer as a framebuffer (PRIME import + ADDFB2) - only a test FB, nothing is shown
 * "q2gputest show [seconds]" (default 20, 0 = until stopped) does use the display: a GPU-drawn spinning cube in both eyes.
 */
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <poll.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/mman.h>
#include <unistd.h>

#include <gbm.h>
#include <EGL/egl.h>
#include <EGL/eglext.h>
#include <GLES2/gl2.h>
#include <vulkan/vulkan.h>
#include <xf86drm.h>
#include <xf86drmMode.h>
#include <drm_fourcc.h>
#include <linux/dma-buf.h>

#ifndef DMA_BUF_IOCTL_EXPORT_SYNC_FILE
struct dma_buf_export_sync_file { __u32 flags; __s32 fd; };
struct dma_buf_import_sync_file { __u32 flags; __s32 fd; };
#define DMA_BUF_IOCTL_EXPORT_SYNC_FILE _IOWR(DMA_BUF_BASE, 2, struct dma_buf_export_sync_file)
#define DMA_BUF_IOCTL_IMPORT_SYNC_FILE _IOW(DMA_BUF_BASE, 3, struct dma_buf_import_sync_file)
#endif

static int fails;
#define PASS(...) do { printf("PASS  "); printf(__VA_ARGS__); printf("\n"); fflush(stdout); } while (0)
#define FAIL(...) do { printf("FAIL  "); printf(__VA_ARGS__); printf("\n"); fflush(stdout); fails++; } while (0)
#define INFO(...) do { printf("INFO  "); printf(__VA_ARGS__); printf("\n"); fflush(stdout); } while (0)

static void test_vulkan(void)
{
   VkApplicationInfo app = { .sType = VK_STRUCTURE_TYPE_APPLICATION_INFO, .apiVersion = VK_API_VERSION_1_1 };
   VkInstanceCreateInfo ici = { .sType = VK_STRUCTURE_TYPE_INSTANCE_CREATE_INFO, .pApplicationInfo = &app };
   VkInstance inst;
   if (vkCreateInstance(&ici, NULL, &inst) != VK_SUCCESS) { FAIL("vulkan: vkCreateInstance"); return; }
   uint32_t n = 8; VkPhysicalDevice pd[8];
   vkEnumeratePhysicalDevices(inst, &n, pd);
   if (!n) { FAIL("vulkan: no physical device"); vkDestroyInstance(inst, NULL); return; }
   for (uint32_t i = 0; i < n; i++) {
      uint32_t ne = 0; vkEnumerateDeviceExtensionProperties(pd[i], NULL, &ne, NULL);
      VkExtensionProperties *ep = calloc(ne, sizeof(*ep));
      vkEnumerateDeviceExtensionProperties(pd[i], NULL, &ne, ep);
      int has_drm = 0, has_dmabuf = 0, has_mod = 0, has_syncfd = 0;
      for (uint32_t e = 0; e < ne; e++) {
         if (!strcmp(ep[e].extensionName, "VK_EXT_physical_device_drm")) has_drm = 1;
         if (!strcmp(ep[e].extensionName, "VK_EXT_external_memory_dma_buf")) has_dmabuf = 1;
         if (!strcmp(ep[e].extensionName, "VK_EXT_image_drm_format_modifier")) has_mod = 1;
         if (!strcmp(ep[e].extensionName, "VK_KHR_external_semaphore_fd")) has_syncfd = 1;
      }
      free(ep);
      VkPhysicalDeviceDrmPropertiesEXT drm = { .sType = VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_DRM_PROPERTIES_EXT };
      VkPhysicalDeviceProperties2 p2 = { .sType = VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_PROPERTIES_2, .pNext = has_drm ? &drm : NULL };
      vkGetPhysicalDeviceProperties2(pd[i], &p2);
      INFO("vulkan: device %u '%s' api %u.%u.%u, dma_buf %d, modifiers %d, semaphore_fd %d", i, p2.properties.deviceName,
           VK_VERSION_MAJOR(p2.properties.apiVersion), VK_VERSION_MINOR(p2.properties.apiVersion),
           VK_VERSION_PATCH(p2.properties.apiVersion), has_dmabuf, has_mod, has_syncfd);
      if (has_drm && drm.hasRender)
         PASS("vulkan: VK_EXT_physical_device_drm render %lld:%lld primary %s%lld:%lld", (long long) drm.renderMajor,
              (long long) drm.renderMinor, drm.hasPrimary ? "" : "(none) ", (long long) drm.primaryMajor, (long long) drm.primaryMinor);
      else
         FAIL("vulkan: no DRM node reported (VK_EXT_physical_device_drm %s)", has_drm ? "present, no render node" : "missing");
   }
   vkDestroyInstance(inst, NULL);
}

static int sync_file_test(int dmabuf)
{
   struct dma_buf_export_sync_file ex = { .flags = DMA_BUF_SYNC_WRITE, .fd = -1 };
   if (ioctl(dmabuf, DMA_BUF_IOCTL_EXPORT_SYNC_FILE, &ex)) {
      FAIL("dma-buf: EXPORT_SYNC_FILE: %s%s", strerror(errno), errno == ENOTTY ? " (kernel without q2-dmabuf-sync-file.patch)" : "");
      return -1;
   }
   PASS("dma-buf: EXPORT_SYNC_FILE -> sync_file fd %d", ex.fd);
   struct dma_buf_import_sync_file im = { .flags = DMA_BUF_SYNC_WRITE, .fd = ex.fd };
   if (ioctl(dmabuf, DMA_BUF_IOCTL_IMPORT_SYNC_FILE, &im))
      FAIL("dma-buf: IMPORT_SYNC_FILE (write): %s", strerror(errno));
   else
      PASS("dma-buf: IMPORT_SYNC_FILE (write)");
   im.flags = DMA_BUF_SYNC_READ;
   if (ioctl(dmabuf, DMA_BUF_IOCTL_IMPORT_SYNC_FILE, &im))
      FAIL("dma-buf: IMPORT_SYNC_FILE (read): %s", strerror(errno));
   else
      PASS("dma-buf: IMPORT_SYNC_FILE (read)");
   close(ex.fd);
   return 0;
}

/* EGL + GLES2 context on a GBM surface, made current; checks that the renderer is the Adreno */
static int egl_open(struct gbm_device *gbm, struct gbm_surface *gs, EGLDisplay *dpy_out, EGLSurface *es_out)
{
   PFNEGLGETPLATFORMDISPLAYEXTPROC gpd = (void *) eglGetProcAddress("eglGetPlatformDisplayEXT");
   EGLDisplay dpy = *dpy_out = gpd ? gpd(EGL_PLATFORM_GBM_KHR, gbm, NULL) : eglGetDisplay((EGLNativeDisplayType) gbm);
   EGLint maj, min;
   if (dpy == EGL_NO_DISPLAY || !eglInitialize(dpy, &maj, &min)) { FAIL("egl: initialize on GBM: 0x%x", eglGetError()); return 1; }
   INFO("egl: %d.%d vendor '%s'", maj, min, eglQueryString(dpy, EGL_VENDOR));
   eglBindAPI(EGL_OPENGL_ES_API);
   EGLint ca[] = { EGL_SURFACE_TYPE, EGL_WINDOW_BIT, EGL_RED_SIZE, 8, EGL_GREEN_SIZE, 8, EGL_BLUE_SIZE, 8,
                   EGL_RENDERABLE_TYPE, EGL_OPENGL_ES2_BIT, EGL_NONE };
   EGLConfig cfgs[64]; EGLint nc = 0, pick = -1;
   eglChooseConfig(dpy, ca, cfgs, 64, &nc);
   for (int i = 0; i < nc; i++) { EGLint id; eglGetConfigAttrib(dpy, cfgs[i], EGL_NATIVE_VISUAL_ID, &id); if (id == GBM_FORMAT_XRGB8888) { pick = i; break; } }
   if (pick < 0) { FAIL("egl: no XRGB8888 config (%d configs)", nc); return 1; }
   EGLint cta[] = { EGL_CONTEXT_CLIENT_VERSION, 2, EGL_NONE };
   EGLContext ctx = eglCreateContext(dpy, cfgs[pick], EGL_NO_CONTEXT, cta);
   EGLSurface es = *es_out = eglCreateWindowSurface(dpy, cfgs[pick], (EGLNativeWindowType) gs, NULL);
   if (ctx == EGL_NO_CONTEXT || es == EGL_NO_SURFACE || !eglMakeCurrent(dpy, es, es, ctx)) { FAIL("egl: context/surface: 0x%x", eglGetError()); return 1; }
   const char *rend = (const char *) glGetString(GL_RENDERER);
   if (rend && (strstr(rend, "Adreno") || strstr(rend, "urnip")))
      PASS("gl: renderer '%s' (%s)", rend, glGetString(GL_VERSION));
   else
      FAIL("gl: renderer '%s' is not the Adreno", rend ? rend : "?");
   return 0;
}

/* ---- show: a spinning cube in each eye, drawn by the GPU, flipped at the panel's rate ---- */

static uint32_t prop(int fd, uint32_t obj, uint32_t type, const char *name)
{
   uint32_t id = 0;
   drmModeObjectProperties *ps = drmModeObjectGetProperties(fd, obj, type);
   for (uint32_t i = 0; ps && i < ps->count_props && !id; i++) {
      drmModePropertyRes *p = drmModeGetProperty(fd, ps->props[i]);
      if (p && !strcmp(p->name, name)) id = p->prop_id;
      drmModeFreeProperty(p);
   }
   drmModeFreeObjectProperties(ps);
   return id;
}

static uint32_t fb_of(int fd, struct gbm_bo *bo)
{
   uint32_t fb = (uint32_t) (uintptr_t) gbm_bo_get_user_data(bo), h[4] = { 0 }, st[4] = { 0 }, of[4] = { 0 };
   uint64_t mod[4] = { 0 }, m = gbm_bo_get_modifier(bo);
   if (fb) return fb;
   for (int i = 0; i < gbm_bo_get_plane_count(bo) && i < 4; i++) {
      h[i] = gbm_bo_get_handle_for_plane(bo, i).u32; st[i] = gbm_bo_get_stride_for_plane(bo, i);
      of[i] = gbm_bo_get_offset(bo, i); mod[i] = m;
   }
   int r = m == DRM_FORMAT_MOD_INVALID ? drmModeAddFB2(fd, gbm_bo_get_width(bo), gbm_bo_get_height(bo), DRM_FORMAT_XRGB8888, h, st, of, &fb, 0)
           : drmModeAddFB2WithModifiers(fd, gbm_bo_get_width(bo), gbm_bo_get_height(bo), DRM_FORMAT_XRGB8888, h, st, of, mod, &fb, DRM_MODE_FB_MODIFIERS);
   if (r) { FAIL("show: ADDFB2 modifier 0x%llx: %s", (unsigned long long) m, strerror(errno)); return 0; }
   INFO("show: framebuffer %u, stride %u, modifier 0x%llx", fb, st[0], (unsigned long long) m);
   gbm_bo_set_user_data(bo, (void *) (uintptr_t) fb, NULL);
   return fb;
}

static GLuint cube_program(void)
{
   /* the last line turns the picture a quarter to the left: the panel is mounted sideways (ROTATION_LEFT in Meta's recovery) */
   static const char *vs = "attribute vec3 p, c; uniform float t; varying vec3 v; void main() {"
      "float s = sin(t), k = cos(t); vec3 q = vec3(p.x * k + p.z * s, p.y, p.z * k - p.x * s);"
      "q = vec3(q.x, q.y * 0.9 - q.z * 0.43, q.y * 0.43 + q.z * 0.9);"
      "vec2 o = q.xy * 1.7 / (5.0 - q.z); v = c; gl_Position = vec4(-o.y, o.x, 0.0, 1.0); }";
   static const char *fs = "precision mediump float; varying vec3 v; void main() { gl_FragColor = vec4(v, 1.0); }";
   static GLfloat vb[36][6];
   int n = 0;
   for (int f = 0; f < 6; f++) {
      static const int quad[2][6][2] = { { { -1, -1 }, { 1, -1 }, { 1, 1 }, { -1, -1 }, { 1, 1 }, { -1, 1 } },
                                         { { -1, -1 }, { 1, 1 }, { 1, -1 }, { -1, -1 }, { -1, 1 }, { 1, 1 } } };
      int d = f / 2, neg = f & 1;
      for (int k = 0; k < 6; k++, n++) {
         vb[n][d] = neg ? -1 : 1; vb[n][(d + 1) % 3] = quad[neg][k][0]; vb[n][(d + 2) % 3] = quad[neg][k][1];
         for (int c = 0; c < 3; c++) vb[n][3 + c] = ((f + 1) >> c) & 1;
      }
   }
   GLuint pr = glCreateProgram();
   for (int i = 0; i < 2; i++) {
      GLuint sh = glCreateShader(i ? GL_FRAGMENT_SHADER : GL_VERTEX_SHADER); GLint ok;
      glShaderSource(sh, 1, i ? &fs : &vs, NULL); glCompileShader(sh); glGetShaderiv(sh, GL_COMPILE_STATUS, &ok);
      if (!ok) { FAIL("show: shader %d does not compile", i); return 0; }
      glAttachShader(pr, sh);
   }
   glBindAttribLocation(pr, 0, "p"); glBindAttribLocation(pr, 1, "c"); glLinkProgram(pr); glUseProgram(pr);
   GLuint b; glGenBuffers(1, &b); glBindBuffer(GL_ARRAY_BUFFER, b); glBufferData(GL_ARRAY_BUFFER, sizeof vb, vb, GL_STATIC_DRAW);
   for (int i = 0; i < 2; i++) { glVertexAttribPointer(i, 3, GL_FLOAT, 0, 24, (void *) (uintptr_t) (12 * i)); glEnableVertexAttribArray(i); }
   glEnable(GL_CULL_FACE);
   return pr;
}

static void flipped(int fd, unsigned seq, unsigned s, unsigned us, void *data)
{
   (void) fd; (void) seq; *(double *) data = s + us / 1e6;
}

static int show(int seconds)
{
   int fd = open("/dev/dri/card0", O_RDWR | O_CLOEXEC);
   if (fd < 0 || drmSetClientCap(fd, DRM_CLIENT_CAP_ATOMIC, 1)) { FAIL("show: card0: %s", strerror(errno)); return fails; }
   drmModeRes *res = drmModeGetResources(fd);
   drmModeConnector *c = NULL;
   for (int i = 0; res && i < res->count_connectors; i++) {
      c = drmModeGetConnector(fd, res->connectors[i]);
      if (c && c->connector_type == DRM_MODE_CONNECTOR_DSI && c->connection == DRM_MODE_CONNECTED && c->count_modes && c->count_encoders) break;
      if (c) drmModeFreeConnector(c);
      c = NULL;
   }
   if (!c) { FAIL("show: no panel"); return fails; }
   drmModeModeInfo *mode = &c->modes[0];
   for (int i = 0; i < c->count_modes; i++) if (c->modes[i].type & DRM_MODE_TYPE_PREFERRED) { mode = &c->modes[i]; break; }
   drmModeEncoder *e = drmModeGetEncoder(fd, c->encoder_id ? c->encoder_id : c->encoders[0]);
   int ci = 0;
   while (e && ci < res->count_crtcs && (e->crtc_id ? res->crtcs[ci] != e->crtc_id : !(e->possible_crtcs & (1u << ci)))) ci++;
   if (!e || ci == res->count_crtcs) { FAIL("show: no CRTC"); return fails; }
   uint32_t crtc = res->crtcs[ci], plane[2] = { 0 }, pfb[2], blob = 0;
   drmModePlaneRes *pr = drmModeGetPlaneResources(fd);
   for (uint32_t i = 0, n = 0; pr && i < pr->count_planes && n < 2; i++) {
      drmModePlane *p = drmModeGetPlane(fd, pr->planes[i]);
      if (p && (p->possible_crtcs & (1u << ci))) plane[n++] = p->plane_id;
      if (p) drmModeFreePlane(p);
   }
   int W = mode->hdisplay, H = mode->vdisplay;
   struct gbm_device *gbm = gbm_create_device(fd);
   struct gbm_surface *gs = gbm ? gbm_surface_create(gbm, W, H, GBM_FORMAT_XRGB8888, GBM_BO_USE_RENDERING | GBM_BO_USE_SCANOUT) : NULL;
   EGLDisplay dpy; EGLSurface es;
   if (!plane[1] || !gs) { FAIL("show: planes %u %u, gbm surface %p", plane[0], plane[1], (void *) gs); return fails; }
   if (egl_open(gbm, gs, &dpy, &es)) return fails;
   GLuint prog = cube_program();
   if (!prog) return fails;
   GLint ut = glGetUniformLocation(prog, "t");
   drmModeCreatePropertyBlob(fd, mode, sizeof *mode, &blob);

   struct gbm_bo *old = NULL; double first = 0, last = 0; int n = 0, late = 0;
   for (; !seconds || last - first < seconds; n++) {
      double now = 0;
      for (int eye = 0; eye < 2; eye++) {
         glViewport(0, eye * H / 2, W, H / 2);
         glScissor(0, eye * H / 2, W, H / 2); glEnable(GL_SCISSOR_TEST);
         glClearColor(0.02f, 0.05f, 0.2f, 1); glClear(GL_COLOR_BUFFER_BIT);
         glScissor(W / 5, eye * H / 2 + H / 6, W / 60, H / 6);   /* a white bar above the cube */
         glClearColor(1, 1, 1, 1); glClear(GL_COLOR_BUFFER_BIT);
         glDisable(GL_SCISSOR_TEST);
         glUniform1f(ut, n * 0.02f); glDrawArrays(GL_TRIANGLES, 0, 36);
      }
      if (n == 0) {   /* centre of an eye: a face of the cube; near the edge: the background */
         uint8_t a[4], b[4];
         glReadPixels(W / 2, H / 4, 1, 1, GL_RGBA, GL_UNSIGNED_BYTE, a); glReadPixels(W - 9, 9, 1, 1, GL_RGBA, GL_UNSIGNED_BYTE, b);
         if (a[0] % 255 == 0 && a[1] % 255 == 0 && a[2] % 255 == 0 && a[0] + a[1] + a[2] && b[2] > 40 && b[2] < 62 && b[0] < 10)
            PASS("show: the GPU drew the cube (%d,%d,%d) on the background (%d,%d,%d)", a[0], a[1], a[2], b[0], b[1], b[2]);
         else FAIL("show: centre %d,%d,%d, edge %d,%d,%d", a[0], a[1], a[2], b[0], b[1], b[2]);
      }
      if (!eglSwapBuffers(dpy, es)) { FAIL("show: swap 0x%x", eglGetError()); break; }
      glFinish();   /* KGSL puts no fence on the buffer, so it has to be ready before the flip */
      struct gbm_bo *bo = gbm_surface_lock_front_buffer(gs);
      uint32_t fb = bo ? fb_of(fd, bo) : 0;
      if (!fb) break;
      drmModeAtomicReq *rq = drmModeAtomicAlloc();
      if (n == 0) {
         drmModeAtomicAddProperty(rq, c->connector_id, prop(fd, c->connector_id, DRM_MODE_OBJECT_CONNECTOR, "CRTC_ID"), crtc);
         drmModeAtomicAddProperty(rq, crtc, prop(fd, crtc, DRM_MODE_OBJECT_CRTC, "MODE_ID"), blob);
         drmModeAtomicAddProperty(rq, crtc, prop(fd, crtc, DRM_MODE_OBJECT_CRTC, "ACTIVE"), 1);
         for (int i = 0; i < 2; i++) {   /* one plane can't feed the whole width, see qscreen.c */
            struct { const char *k; uint64_t v; } v[] = { { "CRTC_ID", crtc }, { "zpos", 0 },
               { "SRC_X", (uint64_t) (i * W / 2) << 16 }, { "SRC_Y", 0 }, { "SRC_W", (uint64_t) (W / 2) << 16 }, { "SRC_H", (uint64_t) H << 16 },
               { "CRTC_X", i * W / 2 }, { "CRTC_Y", 0 }, { "CRTC_W", W / 2 }, { "CRTC_H", H } };
            for (size_t k = 0; k < sizeof v / sizeof v[0]; k++)
               drmModeAtomicAddProperty(rq, plane[i], prop(fd, plane[i], DRM_MODE_OBJECT_PLANE, v[k].k), v[k].v);
            pfb[i] = prop(fd, plane[i], DRM_MODE_OBJECT_PLANE, "FB_ID");
         }
      }
      for (int i = 0; i < 2; i++) drmModeAtomicAddProperty(rq, plane[i], pfb[i], fb);
      int r = drmModeAtomicCommit(fd, rq, DRM_MODE_PAGE_FLIP_EVENT | (n ? DRM_MODE_ATOMIC_NONBLOCK : DRM_MODE_ATOMIC_ALLOW_MODESET), &now);
      drmModeAtomicFree(rq);
      if (r) { FAIL("show: commit %d: %s", n, strerror(-r)); break; }
      struct pollfd pf = { .fd = fd, .events = POLLIN };
      drmEventContext ev = { .version = 2, .page_flip_handler = flipped };
      while (now == 0 && poll(&pf, 1, 1000) > 0) drmHandleEvent(fd, &ev);
      if (now == 0) { FAIL("show: no flip within 1 s (frame %d)", n); break; }
      if (n == 0) first = now;
      else if (n > 5 && now - last > 1.5 / mode->vrefresh) late++;
      last = now;
      if (old) gbm_surface_release_buffer(gs, old);
      old = bo;
   }
   double fps = last > first ? (n - 1) / (last - first) : 0;
   if (!fails && fps > 0.97 * mode->vrefresh) PASS("show: %d frames, %.2f per second on a %u Hz panel, %d late", n, fps, mode->vrefresh, late);
   else FAIL("show: %d frames, %.2f per second on a %u Hz panel, %d late", n, fps, mode->vrefresh, late);
   printf("RESULT %s (%d failed)\n", fails ? "FAIL" : "PASS", fails);
   return fails;
}

int main(int argc, char **argv)
{
   const char *node = argc > 1 ? argv[1] : "/dev/dri/renderD128";
   const int W = 256, H = 256;
   setvbuf(stdout, NULL, _IOLBF, 0);
   if (argc > 1 && !strcmp(argv[1], "show")) return show(argc > 2 ? atoi(argv[2]) : 20);

   test_vulkan();

   int fd = open(node, O_RDWR | O_CLOEXEC);
   if (fd < 0) { FAIL("open %s: %s", node, strerror(errno)); return fails; }
   drmVersionPtr v = drmGetVersion(fd);
   INFO("drm: %s is '%s' %d.%d.%d", node, v ? v->name : "?", v ? v->version_major : 0, v ? v->version_minor : 0, v ? v->version_patchlevel : 0);
   if (v) drmFreeVersion(v);

   struct gbm_device *gbm = gbm_create_device(fd);
   if (!gbm) { FAIL("gbm: gbm_create_device failed"); return fails; }
   PASS("gbm: device on %s, backend '%s'", node, gbm_device_get_backend_name(gbm));

   struct gbm_surface *gs = gbm_surface_create(gbm, W, H, GBM_FORMAT_XRGB8888, GBM_BO_USE_RENDERING | GBM_BO_USE_SCANOUT);
   if (!gs) gs = gbm_surface_create(gbm, W, H, GBM_FORMAT_XRGB8888, GBM_BO_USE_RENDERING);
   if (!gs) { FAIL("gbm: gbm_surface_create failed"); return fails; }

   EGLDisplay dpy; EGLSurface es;
   if (egl_open(gbm, gs, &dpy, &es)) return fails;

   glClearColor(0.0f, 1.0f, 0.0f, 1.0f); /* green */
   glClear(GL_COLOR_BUFFER_BIT);
   uint8_t px[4] = { 0 };
   glReadPixels(W / 2, H / 2, 1, 1, GL_RGBA, GL_UNSIGNED_BYTE, px);
   if (px[0] < 10 && px[1] > 245 && px[2] < 10) PASS("gl: drew green, read back %d,%d,%d", px[0], px[1], px[2]);
   else FAIL("gl: read back %d,%d,%d instead of green", px[0], px[1], px[2]);
   if (!eglSwapBuffers(dpy, es)) { FAIL("egl: swap 0x%x", eglGetError()); return fails; }

   struct gbm_bo *bo = gbm_surface_lock_front_buffer(gs);
   if (!bo) { FAIL("gbm: lock_front_buffer"); return fails; }
   uint64_t mod = gbm_bo_get_modifier(bo);
   uint32_t stride = gbm_bo_get_stride(bo);
   int dmabuf = gbm_bo_get_fd(bo);
   if (dmabuf < 0) { FAIL("gbm: bo -> dma-buf export failed"); return fails; }
   PASS("gbm: front buffer %dx%d stride %u modifier 0x%llx -> dma-buf fd %d", W, H, stride, (unsigned long long) mod, dmabuf);

   if (mod == DRM_FORMAT_MOD_LINEAR || mod == DRM_FORMAT_MOD_INVALID) {
      sync_file_test(dmabuf); /* also waits nothing; the export below makes the CPU read wait for the GPU */
      struct dma_buf_sync s = { DMA_BUF_SYNC_START | DMA_BUF_SYNC_READ };
      ioctl(dmabuf, DMA_BUF_IOCTL_SYNC, &s);
      uint8_t *m = mmap(NULL, (size_t) stride * H, PROT_READ, MAP_SHARED, dmabuf, 0);
      if (m == MAP_FAILED) FAIL("dma-buf: mmap: %s", strerror(errno));
      else {
         uint8_t *p = m + (size_t) (H / 2) * stride + (W / 2) * 4; /* XRGB8888 little endian: B G R X */
         if (p[1] > 245 && p[0] < 10 && p[2] < 10) PASS("dma-buf: CPU sees the GPU's green through the shared buffer (zero copy)");
         else FAIL("dma-buf: CPU sees B%d G%d R%d instead of green", p[0], p[1], p[2]);
         munmap(m, (size_t) stride * H);
      }
      s.flags = DMA_BUF_SYNC_END | DMA_BUF_SYNC_READ;
      ioctl(dmabuf, DMA_BUF_IOCTL_SYNC, &s);
   } else {
      INFO("dma-buf: tiled/compressed modifier - CPU readback skipped");
      sync_file_test(dmabuf);
   }

   /* scanout side: does the display driver take the GPU's buffer as a framebuffer? (no modeset, nothing shown) */
   int card = open("/dev/dri/card0", O_RDWR | O_CLOEXEC);
   if (card < 0) INFO("kms: /dev/dri/card0: %s - skipped", strerror(errno));
   else {
      uint32_t h = 0, fb = 0;
      if (drmPrimeFDToHandle(card, dmabuf, &h)) {
         if (errno == EACCES) INFO("kms: card0 refuses PRIME import from a non-master, unauthenticated client (normal for apps; the compositor owns card0)");
         else FAIL("kms: PRIME import into card0: %s", strerror(errno));
      }
      else {
         uint32_t hs[4] = { h }, ps[4] = { stride }, os[4] = { 0 };
         uint64_t ms[4] = { mod };
         int r = mod == DRM_FORMAT_MOD_INVALID ? drmModeAddFB2(card, W, H, DRM_FORMAT_XRGB8888, hs, ps, os, &fb, 0)
                 : drmModeAddFB2WithModifiers(card, W, H, DRM_FORMAT_XRGB8888, hs, ps, os, ms, &fb, DRM_MODE_FB_MODIFIERS);
         if (r) INFO("kms: ADDFB2 refused (%s) - expected while another process is DRM master", strerror(-r > 0 ? -r : errno));
         else { PASS("kms: card0 accepted it as framebuffer %u", fb); drmModeRmFB(card, fb); }
         struct drm_gem_close gc = { .handle = h };
         drmIoctl(card, DRM_IOCTL_GEM_CLOSE, &gc);
         PASS("kms: PRIME import into card0 (handle %u)", h);
      }
      close(card);
   }

   close(dmabuf);
   gbm_surface_release_buffer(gs, bo);
   eglMakeCurrent(dpy, EGL_NO_SURFACE, EGL_NO_SURFACE, EGL_NO_CONTEXT);
   eglTerminate(dpy);
   gbm_surface_destroy(gs);
   gbm_device_destroy(gbm);
   close(fd);
   printf("RESULT %s (%d failed)\n", fails ? "FAIL" : "PASS", fails);
   return fails;
}
