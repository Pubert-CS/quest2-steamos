/* An OpenXR layer for Steam's Android games on the Quest 3S: the whole picture is drawn in full detail.
 *
 * Games made for the Steam Frame ask for foveation (XR_FB_foveation), which follows the eyes there.  Without eye tracking SteamVR has
 * the driver draw Gorilla Tag in blocks of up to 4x4 pixels everywhere.  The extension has to stay (the game crashes when it cleans up
 * a profile it did not get), so every profile a game makes becomes the one without foveation.
 *
 * clang --target=aarch64-linux-android30 -shared -fPIC -O2 -Wall -s -I <OpenXR-SDK/include> sharp.c -o libXrApiLayer_Q3S_sharp.so -llog */
#include <android/log.h>
#include <string.h>
#include <openxr/openxr.h>
#include <openxr/openxr_loader_negotiation.h>

#define LAYER "XR_APILAYER_Q3S_sharp"

static PFN_xrGetInstanceProcAddr next_proc;
static PFN_xrCreateFoveationProfileFB next_profile;

static XRAPI_ATTR XrResult XRAPI_CALL create_profile(XrSession session, const XrFoveationProfileCreateInfoFB *info, XrFoveationProfileFB *profile)
{
   XrFoveationLevelProfileCreateInfoFB none = { XR_TYPE_FOVEATION_LEVEL_PROFILE_CREATE_INFO_FB, NULL, XR_FOVEATION_LEVEL_NONE_FB, 0,
                                                XR_FOVEATION_DYNAMIC_DISABLED_FB };
   XrFoveationProfileCreateInfoFB copy = { XR_TYPE_FOVEATION_PROFILE_CREATE_INFO_FB, &none };
   int asked = -1;
   for (const XrBaseInStructure *s = info ? info->next : NULL; s; s = s->next)
      if (s->type == XR_TYPE_FOVEATION_LEVEL_PROFILE_CREATE_INFO_FB)
         asked = ((const XrFoveationLevelProfileCreateInfoFB *) s)->level;
   XrResult r = next_profile(session, &copy, profile);
   __android_log_print(ANDROID_LOG_INFO, "q3ssharp", "foveation level %d -> none: %d", asked, r);
   return r;
}

static XRAPI_ATTR XrResult XRAPI_CALL get_proc(XrInstance instance, const char *name, PFN_xrVoidFunction *function)
{
   if (!next_proc)
      return XR_ERROR_HANDLE_INVALID;
   XrResult r = next_proc(instance, name, function);
   if (XR_SUCCEEDED(r) && !strcmp(name, "xrCreateFoveationProfileFB")) {
      next_profile = (PFN_xrCreateFoveationProfileFB) *function;
      *function = (PFN_xrVoidFunction) create_profile;
   }
   return r;
}

static XRAPI_ATTR XrResult XRAPI_CALL create_instance(const XrInstanceCreateInfo *info, const XrApiLayerCreateInfo *layer, XrInstance *instance)
{
   if (!layer || !layer->nextInfo || strcmp(layer->nextInfo->layerName, LAYER))
      return XR_ERROR_INITIALIZATION_FAILED;
   next_proc = layer->nextInfo->nextGetInstanceProcAddr;
   XrApiLayerCreateInfo down = *layer;
   down.nextInfo = layer->nextInfo->next;
   return layer->nextInfo->nextCreateApiLayerInstance(info, &down, instance);
}

__attribute__((visibility("default"))) XRAPI_ATTR XrResult XRAPI_CALL
xrNegotiateLoaderApiLayerInterface(const XrNegotiateLoaderInfo *loader, const char *name, XrNegotiateApiLayerRequest *request)
{
   if (!loader || !request || (name && strcmp(name, LAYER)) ||
       loader->minInterfaceVersion > XR_CURRENT_LOADER_API_LAYER_VERSION || loader->maxInterfaceVersion < XR_CURRENT_LOADER_API_LAYER_VERSION)
      return XR_ERROR_INITIALIZATION_FAILED;
   request->layerInterfaceVersion = XR_CURRENT_LOADER_API_LAYER_VERSION;
   request->layerApiVersion = XR_MAKE_VERSION(1, 0, 0);
   request->getInstanceProcAddr = get_proc;
   request->createApiLayerInstance = create_instance;
   return XR_SUCCESS;
}
