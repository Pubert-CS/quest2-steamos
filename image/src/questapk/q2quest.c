/* OpenXR API layer for Quest APKs started from tools/q2apps/apk.py on a Quest 2 (Lepton + SteamVR).
 *
 * Meta's OVRPlugin stops with "Non-Oculus OpenXR runtime is not supported" unless the runtime is called "Oculus".  The
 * headset is a Quest 2 and SteamVR implements the OpenXR calls, so this layer changes that name.
 * OVRPlugin also asks for "scaled bin" foveation on OpenGL ES eye images; SteamVR then refuses to create them ("Foveation
 * scaled bin not supported").  It only saves GPU time, so that request is left out.
 * SteamVR has no GL_RGBA8 images on OpenGL ES (OVRPlugin always makes a 1x1 one; games in gamma colour space use it for the
 * eyes).  They get GL_SRGB8_ALPHA8: the same bits, and GL is told not to encode while such an image is the one acquired.
 * A tracking space SteamVR does not know is replaced by the stage (floor) or local (seated) one; without it OVRPlugin
 * goes on with an empty handle and has no head tracking.
 * The layer is mounted into the container only for such a launch (LEPTON_Q2_XRLOADER); Steam's own Android games never see it.
 *
 * Oculus mode (tools/q2apps/apk.py): the manifest then lists the extensions in "extras" below, which Quest games ask for and
 * SteamVR does not have.  Everything they do is here, on top of SteamVR's own calls.  In SteamVR mode the manifest lists none,
 * so no game can switch them on.  What needs Meta's own services (passthrough, room, face and body) is not offered.
 *
 * Quest games are tuned for Meta's eye size and its foveation.  SteamVR asks for more pixels and has none, so frames took
 * longer than the display shows them.  The recommended size is made smaller by "q2_eye_scale" of the manifest (apk.py).
 *
 * Build: clang --target=aarch64-linux-android30 -shared -fPIC -O2 -I<openxr include> q2quest.c -o libXrApiLayer_Q2_quest.so -Wl,-z,defs -llog -lGLESv3 -lm
 */
#include <math.h>
#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <android/log.h>
#include <GLES3/gl32.h>
#include <openxr/openxr.h>
#include <openxr/openxr_loader_negotiation.h>

#define LAYER "XR_APILAYER_Q2_quest"
#define FRAMEBUFFER_SRGB 0x8DB9   /* GL_EXT_sRGB_write_control */

static PFN_xrGetInstanceProcAddr next_proc;
static PFN_xrGetInstanceProperties next_properties;
static PFN_xrCreateSwapchain next_swapchain;
static PFN_xrAcquireSwapchainImage next_acquire;
static PFN_xrCreateReferenceSpace next_space;
static PFN_xrEnumerateViewConfigurationViews next_views;
static float eye_scale = 1;
#define MAX_PLAIN 32
static XrSwapchain plain[MAX_PLAIN];   /* made as sRGB, asked for as RGBA8 */
static unsigned plain_count;

/* ---- Oculus mode: the extensions of the manifest */
enum { SPACES, PERFORMANCE, THREADS, COLOUR, TIMESPEC, ENVELOPE, PCM, AIM, SAMPLER, EXTRAS };
static const char *const extras[EXTRAS] = {
   "XR_OCULUS_common_reference_spaces", "XR_EXT_performance_settings", "XR_KHR_android_thread_settings", "XR_FB_color_space",
   "XR_KHR_convert_timespec_time", "XR_FB_haptic_amplitude_envelope", "XR_FB_haptic_pcm", "XR_FB_hand_tracking_aim",
   "XR_FB_swapchain_update_state_opengl_es" };
static int on[EXTRAS];
/* XR_OCULUS_common_reference_spaces, not in the public headers; from how OVRPlugin 1.92 uses them */
#define SPACE_RAW_OCULUS ((XrReferenceSpaceType) 1000043000)           /* never recentred */
#define SPACE_LOCAL_FLOOR_OCULUS ((XrReferenceSpaceType) 1000043001)

static PFN_xrApplyHapticFeedback next_haptic;
static PFN_xrStopHapticFeedback next_stop;
static PFN_xrDestroySession next_end;
static PFN_xrDestroyInstance next_destroy;
static PFN_xrGetSystemProperties next_system;
static PFN_xrLocateHandJointsEXT next_joints;
static PFN_xrEnumerateReferenceSpaces next_spaces;
static PFN_xrUpdateSwapchainFB next_update;
static PFN_xrGetSwapchainStateFB next_state;

/* SteamVR's XrTime is CLOCK_MONOTONIC in nanoseconds */
static XRAPI_ATTR XrResult XRAPI_CALL time_from_timespec(XrInstance instance, const struct timespec *in, XrTime *out)
{
   (void) instance;
   if (!in || !out)
      return XR_ERROR_VALIDATION_FAILURE;
   *out = in->tv_sec * 1000000000LL + in->tv_nsec;
   return *out > 0 ? XR_SUCCESS : XR_ERROR_TIME_INVALID;
}

static XRAPI_ATTR XrResult XRAPI_CALL time_to_timespec(XrInstance instance, XrTime in, struct timespec *out)
{
   (void) instance;
   if (!out)
      return XR_ERROR_VALIDATION_FAILURE;
   if (in <= 0)
      return XR_ERROR_TIME_INVALID;
   out->tv_sec = in / 1000000000LL;
   out->tv_nsec = in % 1000000000LL;
   return XR_SUCCESS;
}

/* Hints: the port runs the clocks and the scheduler itself */
static XRAPI_ATTR XrResult XRAPI_CALL set_performance(XrSession session, XrPerfSettingsDomainEXT domain, XrPerfSettingsLevelEXT level)
{
   (void) session;
   if (domain != XR_PERF_SETTINGS_DOMAIN_CPU_EXT && domain != XR_PERF_SETTINGS_DOMAIN_GPU_EXT)
      return XR_ERROR_VALIDATION_FAILURE;
   static int last[2] = { -1, -1 };   /* some games say it every frame */
   int gpu = domain == XR_PERF_SETTINGS_DOMAIN_GPU_EXT;
   if (last[gpu] != (int) level)
      __android_log_print(ANDROID_LOG_INFO, "q2quest", "performance hint: %s %d", gpu ? "gpu" : "cpu", level);
   last[gpu] = level;
   return XR_SUCCESS;
}

static XRAPI_ATTR XrResult XRAPI_CALL set_thread(XrSession session, int type, uint32_t thread)
{
   (void) session;
   __android_log_print(ANDROID_LOG_INFO, "q2quest", "thread hint: %u is of type %d", thread, type);
   return XR_SUCCESS;
}

/* The panel shows the game's colours as they are: "unmanaged" and the Quest's own are the same thing here */
static XRAPI_ATTR XrResult XRAPI_CALL list_colours(XrSession session, uint32_t room, uint32_t *count, XrColorSpaceFB *out)
{
   static const XrColorSpaceFB have[] = { XR_COLOR_SPACE_UNMANAGED_FB, XR_COLOR_SPACE_QUEST_FB };
   (void) session;
   if (!count)
      return XR_ERROR_VALIDATION_FAILURE;
   *count = 2;
   if (!room)
      return XR_SUCCESS;
   if (room < 2)
      return XR_ERROR_SIZE_INSUFFICIENT;
   memcpy(out, have, sizeof have);
   return XR_SUCCESS;
}

static XRAPI_ATTR XrResult XRAPI_CALL set_colour(XrSession session, const XrColorSpaceFB space)
{
   (void) session;
   if (space < XR_COLOR_SPACE_UNMANAGED_FB || space > XR_COLOR_SPACE_ADOBE_RGB_FB)
      return XR_ERROR_COLOR_SPACE_UNSUPPORTED_FB;
   if (space != XR_COLOR_SPACE_UNMANAGED_FB && space != XR_COLOR_SPACE_QUEST_FB)
      __android_log_print(ANDROID_LOG_INFO, "q2quest", "colour space %d is shown without conversion", space);
   return XR_SUCCESS;
}

static XRAPI_ATTR XrResult XRAPI_CALL system_properties(XrInstance instance, XrSystemId id, XrSystemProperties *out)
{
   XrResult r = next_system(instance, id, out);
   if (XR_SUCCEEDED(r) && on[COLOUR])
      for (XrBaseOutStructure *s = (XrBaseOutStructure *) out->next; s; s = s->next)
         if (s->type == XR_TYPE_SYSTEM_COLOR_SPACE_PROPERTIES_FB)
            ((XrSystemColorSpacePropertiesFB *) s)->colorSpace = XR_COLOR_SPACE_QUEST_FB;
   return r;
}

static XRAPI_ATTR XrResult XRAPI_CALL list_spaces(XrSession session, uint32_t room, uint32_t *count, XrReferenceSpaceType *out)
{
   uint32_t n = 0;
   XrResult r = next_spaces(session, 0, &n, NULL);
   if (XR_FAILED(r) || !count)
      return XR_FAILED(r) ? r : XR_ERROR_VALIDATION_FAILURE;
   *count = n + 2;
   if (!room)
      return XR_SUCCESS;
   if (room < n + 2)
      return XR_ERROR_SIZE_INSUFFICIENT;
   r = next_spaces(session, n, &n, out);
   out[n] = SPACE_RAW_OCULUS;
   out[n + 1] = SPACE_LOCAL_FLOOR_OCULUS;
   return r;
}

/* How the compositor samples an OpenGL ES image.  SteamVR filters linearly and clamps, which is what games ask for */
struct sampler { XrStructureType type; void *next; uint32_t min, mag, wrap_s, wrap_t, r, g, b, a; float anisotropy, border[4]; };

static XRAPI_ATTR XrResult XRAPI_CALL update_swapchain(XrSwapchain swapchain, const XrSwapchainStateBaseHeaderFB *state)
{
   if (state && state->type == XR_TYPE_SWAPCHAIN_STATE_SAMPLER_OPENGL_ES_FB)
      return XR_SUCCESS;
   return next_update(swapchain, state);
}

static XRAPI_ATTR XrResult XRAPI_CALL swapchain_state(XrSwapchain swapchain, XrSwapchainStateBaseHeaderFB *state)
{
   if (state && state->type == XR_TYPE_SWAPCHAIN_STATE_SAMPLER_OPENGL_ES_FB) {
      struct sampler *s = (struct sampler *) state;
      s->min = s->mag = GL_LINEAR;
      s->wrap_s = s->wrap_t = GL_CLAMP_TO_EDGE;
      s->r = GL_RED; s->g = GL_GREEN; s->b = GL_BLUE; s->a = GL_ALPHA;
      s->anisotropy = 1;
      memset(s->border, 0, sizeof s->border);
      return XR_SUCCESS;
   }
   return next_state(swapchain, state);
}

/* ---- pointing and pinching with the bare hand, from SteamVR's hand joints */
static XrVector3f turn(XrQuaternionf q, XrVector3f v)
{
   XrVector3f t = { 2 * (q.y * v.z - q.z * v.y), 2 * (q.z * v.x - q.x * v.z), 2 * (q.x * v.y - q.y * v.x) };
   return (XrVector3f) { v.x + q.w * t.x + q.y * t.z - q.z * t.y, v.y + q.w * t.y + q.z * t.x - q.x * t.z,
                         v.z + q.w * t.z + q.x * t.y - q.y * t.x };
}

static float pinch(const XrHandJointLocationEXT *joints, int tip)
{
   XrVector3f a = joints[XR_HAND_JOINT_THUMB_TIP_EXT].pose.position, b = joints[tip].pose.position;
   float d = sqrtf((a.x - b.x) * (a.x - b.x) + (a.y - b.y) * (a.y - b.y) + (a.z - b.z) * (a.z - b.z));
   float s = (0.05f - d) / 0.035f;   /* 1 from 1.5 cm between the tips, 0 from 5 cm */
   return s < 0 ? 0 : s > 1 ? 1 : s;
}

static XRAPI_ATTR XrResult XRAPI_CALL locate_joints(XrHandTrackerEXT tracker, const XrHandJointsLocateInfoEXT *info, XrHandJointLocationsEXT *out)
{
   XrResult r = next_joints(tracker, info, out);
   if (XR_FAILED(r))
      return r;
   for (XrBaseOutStructure *s = (XrBaseOutStructure *) out->next; s; s = s->next) {
      if (s->type != XR_TYPE_HAND_TRACKING_AIM_STATE_FB)
         continue;
      XrHandTrackingAimStateFB *aim = (XrHandTrackingAimStateFB *) s;
      const XrSpaceLocationFlags both = XR_SPACE_LOCATION_POSITION_VALID_BIT | XR_SPACE_LOCATION_ORIENTATION_VALID_BIT;
      const XrHandJointLocationEXT *j = out->jointLocations;
      aim->status = 0;
      aim->pinchStrengthIndex = aim->pinchStrengthMiddle = aim->pinchStrengthRing = aim->pinchStrengthLittle = 0;
      aim->aimPose = (XrPosef) { { 0, 0, 0, 1 }, { 0, 0, 0 } };
      if (!out->isActive || !j || out->jointCount <= XR_HAND_JOINT_LITTLE_TIP_EXT || (j[XR_HAND_JOINT_PALM_EXT].locationFlags & both) != both)
         continue;
      /* from just in front of the palm along the fingers: a palm's -Z */
      XrVector3f f = turn(j[XR_HAND_JOINT_PALM_EXT].pose.orientation, (XrVector3f) { 0, 0, -0.05f }), p = j[XR_HAND_JOINT_PALM_EXT].pose.position;
      aim->aimPose.orientation = j[XR_HAND_JOINT_PALM_EXT].pose.orientation;
      aim->aimPose.position = (XrVector3f) { p.x + f.x, p.y + f.y, p.z + f.z };
      aim->pinchStrengthIndex = pinch(j, XR_HAND_JOINT_INDEX_TIP_EXT);
      aim->pinchStrengthMiddle = pinch(j, XR_HAND_JOINT_MIDDLE_TIP_EXT);
      aim->pinchStrengthRing = pinch(j, XR_HAND_JOINT_RING_TIP_EXT);
      aim->pinchStrengthLittle = pinch(j, XR_HAND_JOINT_LITTLE_TIP_EXT);
      aim->status = XR_HAND_TRACKING_AIM_COMPUTED_BIT_FB | XR_HAND_TRACKING_AIM_VALID_BIT_FB |
         (aim->pinchStrengthIndex >= 1 ? XR_HAND_TRACKING_AIM_INDEX_PINCHING_BIT_FB : 0) |
         (aim->pinchStrengthMiddle >= 1 ? XR_HAND_TRACKING_AIM_MIDDLE_PINCHING_BIT_FB : 0) |
         (aim->pinchStrengthRing >= 1 ? XR_HAND_TRACKING_AIM_RING_PINCHING_BIT_FB : 0) |
         (aim->pinchStrengthLittle >= 1 ? XR_HAND_TRACKING_AIM_LITTLE_PINCHING_BIT_FB : 0);
   }
   return r;
}

/* ---- vibration that changes over time, played as short steps of SteamVR's plain one */
#define STEP_NS 20000000LL
#define STEPS 256   /* 5 s; what comes after is left out */
#define PCM_RATE 2000.0f
struct buzz { XrSession session; XrAction action; XrPath path; float level[STEPS]; unsigned at, count; };
static struct buzz buzzes[4];
static pthread_mutex_t buzz_lock = PTHREAD_MUTEX_INITIALIZER;
static pthread_cond_t buzz_wake = PTHREAD_COND_INITIALIZER;
static int buzz_running;

static void *buzz_thread(void *unused)
{
   struct timespec next;
   int idle = 1;
   (void) unused;
   pthread_mutex_lock(&buzz_lock);
   for (;;) {
      int busy = 0;
      for (unsigned i = 0; i < 4; i++) {
         struct buzz *b = &buzzes[i];
         if (b->at >= b->count)
            continue;
         float level = b->level[b->at++];
         XrHapticActionInfo info = { XR_TYPE_HAPTIC_ACTION_INFO, NULL, b->action, b->path };
         XrHapticVibration v = { XR_TYPE_HAPTIC_VIBRATION, NULL, STEP_NS * 3 / 2, XR_FREQUENCY_UNSPECIFIED, level };
         if (level > 0.01f)
            next_haptic(b->session, &info, (XrHapticBaseHeader *) &v);
         else
            next_stop(b->session, &info);
         busy = 1;
      }
      if (!busy) {
         idle = 1;
         pthread_cond_wait(&buzz_wake, &buzz_lock);
         continue;
      }
      if (idle)
         clock_gettime(CLOCK_MONOTONIC, &next);
      idle = 0;
      next.tv_nsec += STEP_NS;
      if (next.tv_nsec >= 1000000000L) {
         next.tv_nsec -= 1000000000L;
         next.tv_sec++;
      }
      pthread_mutex_unlock(&buzz_lock);
      clock_nanosleep(CLOCK_MONOTONIC, TIMER_ABSTIME, &next, NULL);
      pthread_mutex_lock(&buzz_lock);
   }
}

static struct buzz *buzz_for(XrSession session, const XrHapticActionInfo *info)   /* locked */
{
   struct buzz *found = NULL;
   for (unsigned i = 0; i < 4; i++) {
      struct buzz *b = &buzzes[i];
      if (b->session == session && b->action == info->action && b->path == info->subactionPath)
         return b;
      if (!found && b->at >= b->count)
         found = b;
   }
   if (!found)
      found = &buzzes[0];
   found->session = session;
   found->action = info->action;
   found->path = info->subactionPath;
   found->at = found->count = 0;
   return found;
}

static float clamp01(float x) { return x > 0 ? x < 1 ? x : 1 : 0; }   /* also for NaN */

static XRAPI_ATTR XrResult XRAPI_CALL apply_haptic(XrSession session, const XrHapticActionInfo *info, const XrHapticBaseHeader *what)
{
   if (!info || !what)
      return next_haptic(session, info, what);
   int envelope = on[ENVELOPE] && what->type == XR_TYPE_HAPTIC_AMPLITUDE_ENVELOPE_VIBRATION_FB;
   int pcm = on[PCM] && what->type == XR_TYPE_HAPTIC_PCM_VIBRATION_FB;
   if (!envelope && !pcm) {   /* a plain one ends what was playing */
      pthread_mutex_lock(&buzz_lock);
      struct buzz *b = buzz_for(session, info);
      b->at = b->count = 0;
      pthread_mutex_unlock(&buzz_lock);
      return next_haptic(session, info, what);
   }
   /* an empty vibration tells whether SteamVR takes this action from this session at all */
   XrHapticVibration none = { XR_TYPE_HAPTIC_VIBRATION, NULL, XR_MIN_HAPTIC_DURATION, XR_FREQUENCY_UNSPECIFIED, 0 };
   XrResult r = next_haptic(session, info, (XrHapticBaseHeader *) &none);
   if (r != XR_SUCCESS)
      return r;
   pthread_mutex_lock(&buzz_lock);
   struct buzz *b = buzz_for(session, info);
   if (envelope) {
      const XrHapticAmplitudeEnvelopeVibrationFB *e = (const XrHapticAmplitudeEnvelopeVibrationFB *) what;
      if (!e->amplitudes || !e->amplitudeCount || e->amplitudeCount > XR_MAX_HAPTIC_AMPLITUDE_ENVELOPE_SAMPLES_FB || e->duration <= 0) {
         pthread_mutex_unlock(&buzz_lock);
         return XR_ERROR_VALIDATION_FAILURE;
      }
      long long steps = (e->duration + STEP_NS - 1) / STEP_NS;
      b->count = steps > STEPS ? STEPS : (unsigned) steps;
      for (unsigned i = 0; i < b->count; i++) {   /* the strongest of what falls into the step */
         uint32_t from = (uint32_t) (i * STEP_NS * (double) e->amplitudeCount / e->duration);
         uint32_t to = (uint32_t) ((i + 1) * STEP_NS * (double) e->amplitudeCount / e->duration);
         float top = 0;
         for (uint32_t k = from; (k < to || k == from) && k < e->amplitudeCount; k++)
            top = fmaxf(top, e->amplitudes[k]);
         b->level[i] = clamp01(top);
      }
      b->at = 0;
   } else {
      const XrHapticPcmVibrationFB *w = (const XrHapticPcmVibrationFB *) what;
      if (!w->buffer || !w->bufferSize || w->bufferSize > XR_MAX_HAPTIC_PCM_BUFFER_SIZE_FB || !w->samplesConsumed || !(w->sampleRate > 0)) {
         pthread_mutex_unlock(&buzz_lock);
         return XR_ERROR_VALIDATION_FAILURE;
      }
      unsigned left = w->append && b->at < b->count ? b->count - b->at : 0;
      memmove(b->level, b->level + b->at, left * sizeof b->level[0]);
      b->at = 0;
      uint32_t per = (uint32_t) (w->sampleRate * (STEP_NS / 1e9)), used = 0;
      if (!per)
         per = 1;
      while (used < w->bufferSize && left < STEPS) {   /* strength of the wave: its mean square; a full sine is 1 */
         double sum = 0;
         uint32_t k = used;
         for (; k < used + per && k < w->bufferSize; k++)
            sum += (double) w->buffer[k] * w->buffer[k];
         b->level[left++] = clamp01((float) sqrt(2 * sum / (k - used)));
         used = k;
      }
      *w->samplesConsumed = used;
      b->count = left;
   }
   if (!buzz_running) {
      pthread_t t;
      buzz_running = !pthread_create(&t, NULL, buzz_thread, NULL);
      if (buzz_running)
         pthread_detach(t);
   }
   pthread_cond_signal(&buzz_wake);
   pthread_mutex_unlock(&buzz_lock);
   return XR_SUCCESS;
}

static XRAPI_ATTR XrResult XRAPI_CALL stop_haptic(XrSession session, const XrHapticActionInfo *info)
{
   if (info) {
      pthread_mutex_lock(&buzz_lock);
      struct buzz *b = buzz_for(session, info);
      b->at = b->count = 0;
      pthread_mutex_unlock(&buzz_lock);
   }
   return next_stop(session, info);
}

static void silence(XrSession session)   /* NULL: all.  Afterwards the thread calls nothing with it any more */
{
   pthread_mutex_lock(&buzz_lock);
   for (unsigned i = 0; i < 4; i++)
      if (session == XR_NULL_HANDLE || buzzes[i].session == session)
         memset(&buzzes[i], 0, sizeof buzzes[i]);
   pthread_mutex_unlock(&buzz_lock);
}

static XRAPI_ATTR XrResult XRAPI_CALL destroy_session(XrSession session)
{
   silence(session);
   return next_end(session);
}

static XRAPI_ATTR XrResult XRAPI_CALL destroy_instance(XrInstance instance)
{
   silence(XR_NULL_HANDLE);
   return next_destroy(instance);
}

static XRAPI_ATTR XrResult XRAPI_CALL sample_rate(XrSession session, const XrHapticActionInfo *info, XrDevicePcmSampleRateStateFB *out)
{
   (void) session;
   if (!info || !out)
      return XR_ERROR_VALIDATION_FAILURE;
   out->sampleRate = PCM_RATE;
   return XR_SUCCESS;
}

static XRAPI_ATTR XrResult XRAPI_CALL get_properties(XrInstance instance, XrInstanceProperties *out)
{
   XrResult r = next_properties(instance, out);
   if (XR_SUCCEEDED(r)) {
      __android_log_print(ANDROID_LOG_INFO, "q2quest", "runtime %s reported as Oculus", out->runtimeName);
      strcpy(out->runtimeName, "Oculus");
   }
   return r;
}

#include "packed.h"

/* "q2_eye_scale": 0.9 in the manifest, which is mounted into the container; 1 without it */
static int json_true(const char *text, const char *key)
{
   size_t len = strlen(key);
   for (const char *p = text; (p = strstr(p, key)); p += len) {
      const char *q = p + len;
      while (*q == ' ' || *q == '\t' || *q == '\r' || *q == '\n') ++q;
      if (*q != ':')
         continue;
      do ++q; while (*q == ' ' || *q == '\t' || *q == '\r' || *q == '\n');
      if (!strncmp(q, "true", 4) &&
          !((q[4] >= 'a' && q[4] <= 'z') || (q[4] >= 'A' && q[4] <= 'Z') ||
            (q[4] >= '0' && q[4] <= '9') || q[4] == '_'))
         return 1;
   }
   return 0;
}

static float read_scale(void)
{
   char text[4096];
   float scale = 1;
   pack_eyes = 0;
   FILE *f = fopen("/vendor/etc/openxr/1/api_layers/implicit.d/XrApiLayer_Q2_quest.json", "r");
   if (!f)
      return 1;
   text[fread(text, 1, sizeof text - 1, f)] = 0;
   fclose(f);
   pack_eyes = json_true(text, "\"q2_pack_eyes\"");
   const char *at = strstr(text, "\"q2_eye_scale\"");
   if (!at || sscanf(at, "\"q2_eye_scale\" : %f", &scale) != 1 || !(scale >= 0.5f && scale <= 1))
      return 1;
   return scale;
}

static XRAPI_ATTR XrResult XRAPI_CALL list_views(XrInstance instance, XrSystemId system, XrViewConfigurationType type,
                                                 uint32_t capacity, uint32_t *count, XrViewConfigurationView *views)
{
   XrResult r = next_views(instance, system, type, capacity, count, views);
   if (XR_SUCCEEDED(r) && capacity && views && count)
      for (uint32_t i = 0; i < *count; i++) {   /* multiples of 32: whole tiles of compressed images */
         uint32_t w = views[i].recommendedImageRectWidth, h = views[i].recommendedImageRectHeight;
         views[i].recommendedImageRectWidth = (uint32_t) (w * eye_scale / 32 + 0.5f) * 32;
         views[i].recommendedImageRectHeight = (uint32_t) (h * eye_scale / 32 + 0.5f) * 32;
         if (!i)
            __android_log_print(ANDROID_LOG_INFO, "q2quest", "eye size %ux%u -> %ux%u", w, h,
                                views[i].recommendedImageRectWidth, views[i].recommendedImageRectHeight);
      }
   return r;
}

static XRAPI_ATTR XrResult XRAPI_CALL create_swapchain(XrSession session, const XrSwapchainCreateInfo *info, XrSwapchain *out)
{
   XrSwapchainCreateInfo copy = *info;
   XrBaseInStructure *before = (XrBaseInStructure *) &copy, *found = NULL;
   for (; before->next; before = (XrBaseInStructure *) before->next) {
      XrBaseInStructure *s = (XrBaseInStructure *) before->next;
      if (s->type == XR_TYPE_SWAPCHAIN_CREATE_INFO_FOVEATION_FB &&
          (((XrSwapchainCreateInfoFoveationFB *) s)->flags & XR_SWAPCHAIN_CREATE_FOVEATION_SCALED_BIN_BIT_FB)) {
         found = s;
         before->next = s->next;
         break;
      }
   }
   if (info->format == GL_RGBA8)
      copy.format = GL_SRGB8_ALPHA8;
   int packed = pack_eyes && !eyes.handle && next_images && next_release && next_frame && next_delete && next_acquire &&
                info->arraySize == 2 && info->sampleCount == 1 && info->faceCount == 1 && info->mipCount == 1 &&
                info->width > 0 && info->width <= 2048 && info->height > 0 &&
                copy.format == GL_SRGB8_ALPHA8 && !info->createFlags;
   if (packed) {
      copy.width *= 2;
      copy.arraySize = 1;
   }
   XrResult r = next_swapchain(session, &copy, out);
   if (packed && XR_SUCCEEDED(r)) {
      eyes.handle = *out;
      eyes.width = info->width;
      eyes.height = info->height;
   }
   if (XR_SUCCEEDED(r) && info->format == GL_RGBA8 && plain_count < MAX_PLAIN)
      plain[plain_count++] = *out;
   if (found)
      before->next = found;   /* the app's own chain as it was */
   __android_log_print(ANDROID_LOG_INFO, "q2quest", "swapchain %ux%u format 0x%llx layers %u samples %u usage 0x%llx%s: %d",
                       info->width, info->height, (long long) info->format, info->arraySize, info->sampleCount,
                       (unsigned long long) info->usageFlags, found ? " without scaled-bin foveation" : "", r);
   return r;
}

static XRAPI_ATTR XrResult XRAPI_CALL acquire_image(XrSwapchain swapchain, const XrSwapchainImageAcquireInfo *info, uint32_t *index)
{
   XrResult r = next_acquire(swapchain, info, index);
   if (XR_SUCCEEDED(r) && swapchain == eyes.handle) {
      if (eyes.pending >= EYE_IMAGES)
         return XR_ERROR_RUNTIME_FAILURE;
      eyes.queue[(eyes.head + eyes.pending) % EYE_IMAGES] = *index;
      ++eyes.pending;
   }
   if (XR_SUCCEEDED(r) && plain_count) {   /* called on the game's render thread, before it draws */
      int is_plain = 0;
      for (unsigned i = 0; i < plain_count; i++)
         is_plain |= plain[i] == swapchain;
      if (is_plain)
         glDisable(FRAMEBUFFER_SRGB);
      else
         glEnable(FRAMEBUFFER_SRGB);
   }
   return r;
}

static XRAPI_ATTR XrResult XRAPI_CALL create_space(XrSession session, const XrReferenceSpaceCreateInfo *info, XrSpace *out)
{
   XrResult r = next_space(session, info, out);
   if (r != XR_ERROR_REFERENCE_SPACE_UNSUPPORTED)
      return r;
   const XrReferenceSpaceType other[] = { info->referenceSpaceType == SPACE_LOCAL_FLOOR_OCULUS ? XR_REFERENCE_SPACE_TYPE_LOCAL_FLOOR_EXT
      : XR_REFERENCE_SPACE_TYPE_STAGE, XR_REFERENCE_SPACE_TYPE_STAGE, XR_REFERENCE_SPACE_TYPE_LOCAL };
   XrReferenceSpaceCreateInfo copy = *info;
   for (unsigned i = 0; i < 3 && XR_FAILED(r); i++) {
      copy.referenceSpaceType = other[i];
      r = next_space(session, &copy, out);
   }
   __android_log_print(ANDROID_LOG_INFO, "q2quest", "tracking space %d is unknown to SteamVR, using %d: %d",
                       info->referenceSpaceType, copy.referenceSpaceType, r);
   return r;
}

static XRAPI_ATTR XrResult XRAPI_CALL get_proc(XrInstance instance, const char *name, PFN_xrVoidFunction *function)
{
   const struct { const char *name; int here; PFN_xrVoidFunction call; } more[] = {
      { "xrConvertTimespecTimeToTimeKHR", on[TIMESPEC], (PFN_xrVoidFunction) time_from_timespec },
      { "xrConvertTimeToTimespecTimeKHR", on[TIMESPEC], (PFN_xrVoidFunction) time_to_timespec },
      { "xrPerfSettingsSetPerformanceLevelEXT", on[PERFORMANCE], (PFN_xrVoidFunction) set_performance },
      { "xrSetAndroidApplicationThreadKHR", on[THREADS], (PFN_xrVoidFunction) set_thread },
      { "xrEnumerateColorSpacesFB", on[COLOUR], (PFN_xrVoidFunction) list_colours },
      { "xrSetColorSpaceFB", on[COLOUR], (PFN_xrVoidFunction) set_colour },
      { "xrGetSystemProperties", on[COLOUR] && next_system, (PFN_xrVoidFunction) system_properties },
      { "xrEnumerateReferenceSpaces", on[SPACES] && next_spaces, (PFN_xrVoidFunction) list_spaces },
      { "xrLocateHandJointsEXT", on[AIM] && next_joints, (PFN_xrVoidFunction) locate_joints },
      { "xrGetDeviceSampleRateFB", on[PCM], (PFN_xrVoidFunction) sample_rate },
      { "xrApplyHapticFeedback", (on[ENVELOPE] || on[PCM]) && next_haptic && next_stop, (PFN_xrVoidFunction) apply_haptic },
      { "xrStopHapticFeedback", (on[ENVELOPE] || on[PCM]) && next_haptic && next_stop, (PFN_xrVoidFunction) stop_haptic },
      { "xrEnumerateSwapchainImages", pack_eyes && next_images, (PFN_xrVoidFunction) images },
      { "xrReleaseSwapchainImage", pack_eyes && next_release, (PFN_xrVoidFunction) release_eye },
      { "xrEndFrame", pack_eyes && next_frame, (PFN_xrVoidFunction) frame },
      { "xrDestroySwapchain", pack_eyes && next_delete, (PFN_xrVoidFunction) delete_eye },
      { "xrDestroySession", next_end != NULL, (PFN_xrVoidFunction) destroy_session },
      { "xrDestroyInstance", next_destroy != NULL, (PFN_xrVoidFunction) destroy_instance },
      { "xrUpdateSwapchainFB", next_update != NULL, (PFN_xrVoidFunction) update_swapchain },
      { "xrGetSwapchainStateFB", next_state != NULL, (PFN_xrVoidFunction) swapchain_state },
   };
   for (unsigned i = 0; i < sizeof more / sizeof *more; i++)
      if (more[i].here && !strcmp(name, more[i].name)) {
         *function = more[i].call;
         return XR_SUCCESS;
      }
   if (next_properties && !strcmp(name, "xrGetInstanceProperties")) {
      *function = (PFN_xrVoidFunction) get_properties;
      return XR_SUCCESS;
   }
   if (next_swapchain && !strcmp(name, "xrCreateSwapchain")) {
      *function = (PFN_xrVoidFunction) create_swapchain;
      return XR_SUCCESS;
   }
   if (next_views && eye_scale < 1 && !strcmp(name, "xrEnumerateViewConfigurationViews")) {
      *function = (PFN_xrVoidFunction) list_views;
      return XR_SUCCESS;
   }
   if (next_acquire && !strcmp(name, "xrAcquireSwapchainImage")) {
      *function = (PFN_xrVoidFunction) acquire_image;
      return XR_SUCCESS;
   }
   if (next_space && !strcmp(name, "xrCreateReferenceSpace")) {
      *function = (PFN_xrVoidFunction) create_space;
      return XR_SUCCESS;
   }
   if (!next_proc) {   /* the loader asks for the layer's own extensions before any instance exists: none */
      *function = NULL;
      return XR_ERROR_HANDLE_INVALID;
   }
   return next_proc(instance, name, function);
}

static XRAPI_ATTR XrResult XRAPI_CALL create_instance(const XrInstanceCreateInfo *info, const XrApiLayerCreateInfo *layer,
                                                      XrInstance *instance)
{
   if (!layer || !layer->nextInfo || strcmp(layer->nextInfo->layerName, LAYER))
      return XR_ERROR_INITIALIZATION_FAILED;
   XrApiLayerCreateInfo down = *layer;
   down.nextInfo = layer->nextInfo->next;
   next_proc = layer->nextInfo->nextGetInstanceProcAddr;
   next_properties = NULL;
   next_swapchain = NULL;
   next_acquire = NULL;
   next_space = NULL;
   next_views = NULL;
   eye_scale = read_scale();
   memset(&eyes,0,sizeof eyes);
   plain_count = 0;
   memset(on, 0, sizeof on);
   next_haptic = NULL; next_stop = NULL; next_end = NULL; next_destroy = NULL; next_system = NULL;
   next_joints = NULL; next_spaces = NULL; next_update = NULL; next_state = NULL;
   /* SteamVR gets the list without what is done here */
   XrInstanceCreateInfo copy = *info;
   uint32_t count = 0;
   int floor = 0;
   const char **names = malloc((info->enabledExtensionCount + 1) * sizeof *names);
   if (!names)
      return XR_ERROR_OUT_OF_MEMORY;
   for (uint32_t i = 0; i < info->enabledExtensionCount; i++) {
      const char *name = info->enabledExtensionNames[i];
      unsigned k = 0;
      while (k < EXTRAS && strcmp(name, extras[k]))
         k++;
      if (k < EXTRAS) {
         on[k] = 1;
         __android_log_print(ANDROID_LOG_INFO, "q2quest", "Oculus mode: %s", name);
      } else
         names[count++] = name;
      floor |= !strcmp(name, "XR_EXT_local_floor");
   }
   if (!floor)
      names[count++] = "XR_EXT_local_floor";   /* for Meta's own floor space */
   copy.enabledExtensionNames = names;
   copy.enabledExtensionCount = count;
   XrResult r = layer->nextInfo->nextCreateApiLayerInstance(&copy, &down, instance);
   if (r == XR_ERROR_EXTENSION_NOT_PRESENT && !floor) {
      copy.enabledExtensionCount = count - 1;
      r = layer->nextInfo->nextCreateApiLayerInstance(&copy, &down, instance);
   }
   free(names);
   if (XR_SUCCEEDED(r)) {
      next_proc(*instance, "xrGetInstanceProperties", (PFN_xrVoidFunction *) &next_properties);
      next_images = NULL; next_release = NULL; next_frame = NULL; next_delete = NULL;
      if (pack_eyes) {
         next_proc(*instance, "xrEnumerateSwapchainImages", (PFN_xrVoidFunction *)&next_images);
         next_proc(*instance, "xrReleaseSwapchainImage", (PFN_xrVoidFunction *)&next_release);
         next_proc(*instance, "xrEndFrame", (PFN_xrVoidFunction *)&next_frame);
         next_proc(*instance, "xrDestroySwapchain", (PFN_xrVoidFunction *)&next_delete);
      }
      next_proc(*instance, "xrCreateSwapchain", (PFN_xrVoidFunction *) &next_swapchain);
      next_proc(*instance, "xrAcquireSwapchainImage", (PFN_xrVoidFunction *) &next_acquire);
      next_proc(*instance, "xrCreateReferenceSpace", (PFN_xrVoidFunction *) &next_space);
      next_proc(*instance, "xrEnumerateViewConfigurationViews", (PFN_xrVoidFunction *) &next_views);
      next_proc(*instance, "xrApplyHapticFeedback", (PFN_xrVoidFunction *) &next_haptic);
      next_proc(*instance, "xrStopHapticFeedback", (PFN_xrVoidFunction *) &next_stop);
      next_proc(*instance, "xrDestroySession", (PFN_xrVoidFunction *) &next_end);
      next_proc(*instance, "xrDestroyInstance", (PFN_xrVoidFunction *) &next_destroy);
      next_proc(*instance, "xrGetSystemProperties", (PFN_xrVoidFunction *) &next_system);
      next_proc(*instance, "xrEnumerateReferenceSpaces", (PFN_xrVoidFunction *) &next_spaces);
      if (XR_FAILED(next_proc(*instance, "xrLocateHandJointsEXT", (PFN_xrVoidFunction *) &next_joints)))
         next_joints = NULL;
      if (XR_FAILED(next_proc(*instance, "xrUpdateSwapchainFB", (PFN_xrVoidFunction *) &next_update)))
         next_update = NULL;
      if (XR_FAILED(next_proc(*instance, "xrGetSwapchainStateFB", (PFN_xrVoidFunction *) &next_state)))
         next_state = NULL;
   }
   return r;
}

__attribute__((visibility("default"))) XRAPI_ATTR XrResult XRAPI_CALL
xrNegotiateLoaderApiLayerInterface(const XrNegotiateLoaderInfo *loader, const char *name, XrNegotiateApiLayerRequest *request)
{
   if (!loader || !request || (name && strcmp(name, LAYER)) ||
       loader->structType != XR_LOADER_INTERFACE_STRUCT_LOADER_INFO ||
       request->structType != XR_LOADER_INTERFACE_STRUCT_API_LAYER_REQUEST ||
       loader->minInterfaceVersion > XR_CURRENT_LOADER_API_LAYER_VERSION ||
       loader->maxInterfaceVersion < XR_CURRENT_LOADER_API_LAYER_VERSION)
      return XR_ERROR_INITIALIZATION_FAILED;
   request->layerInterfaceVersion = XR_CURRENT_LOADER_API_LAYER_VERSION;
   request->layerApiVersion = XR_MAKE_VERSION(1, 0, 0);   /* the API version the game asks for */
   request->getInstanceProcAddr = get_proc;
   request->createApiLayerInstance = create_instance;
   return XR_SUCCESS;
}
