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
 * Build: clang --target=aarch64-linux-android30 -shared -fPIC -O2 -I<openxr include> q2quest.c -o libXrApiLayer_Q2_quest.so -llog
 */
#include <stdlib.h>
#include <string.h>
#include <android/log.h>
#include <GLES3/gl3.h>
#include <openxr/openxr.h>
#include <openxr/openxr_loader_negotiation.h>

#define LAYER "XR_APILAYER_Q2_quest"
#define FRAMEBUFFER_SRGB 0x8DB9   /* GL_EXT_sRGB_write_control */

static PFN_xrGetInstanceProcAddr next_proc;
static PFN_xrGetInstanceProperties next_properties;
static PFN_xrCreateSwapchain next_swapchain;
static PFN_xrAcquireSwapchainImage next_acquire;
static PFN_xrCreateReferenceSpace next_space;
#define MAX_PLAIN 32
static XrSwapchain plain[MAX_PLAIN];   /* made as sRGB, asked for as RGBA8 */
static unsigned plain_count;

static XRAPI_ATTR XrResult XRAPI_CALL get_properties(XrInstance instance, XrInstanceProperties *out)
{
   XrResult r = next_properties(instance, out);
   if (XR_SUCCEEDED(r)) {
      __android_log_print(ANDROID_LOG_INFO, "q2quest", "runtime %s reported as Oculus", out->runtimeName);
      strcpy(out->runtimeName, "Oculus");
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
   XrResult r = next_swapchain(session, &copy, out);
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
   const XrReferenceSpaceType other[] = { XR_REFERENCE_SPACE_TYPE_STAGE, XR_REFERENCE_SPACE_TYPE_LOCAL };
   XrReferenceSpaceCreateInfo copy = *info;
   for (unsigned i = 0; i < 2 && XR_FAILED(r); i++) {
      copy.referenceSpaceType = other[i];
      r = next_space(session, &copy, out);
   }
   __android_log_print(ANDROID_LOG_INFO, "q2quest", "tracking space %d is unknown to SteamVR, using %d: %d",
                       info->referenceSpaceType, copy.referenceSpaceType, r);
   return r;
}

static XRAPI_ATTR XrResult XRAPI_CALL get_proc(XrInstance instance, const char *name, PFN_xrVoidFunction *function)
{
   if (next_properties && !strcmp(name, "xrGetInstanceProperties")) {
      *function = (PFN_xrVoidFunction) get_properties;
      return XR_SUCCESS;
   }
   if (next_swapchain && !strcmp(name, "xrCreateSwapchain")) {
      *function = (PFN_xrVoidFunction) create_swapchain;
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
   plain_count = 0;
   XrResult r = layer->nextInfo->nextCreateApiLayerInstance(info, &down, instance);
   if (XR_SUCCEEDED(r)) {
      next_proc(*instance, "xrGetInstanceProperties", (PFN_xrVoidFunction *) &next_properties);
      next_proc(*instance, "xrCreateSwapchain", (PFN_xrVoidFunction *) &next_swapchain);
      next_proc(*instance, "xrAcquireSwapchainImage", (PFN_xrVoidFunction *) &next_acquire);
      next_proc(*instance, "xrCreateReferenceSpace", (PFN_xrVoidFunction *) &next_space);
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
