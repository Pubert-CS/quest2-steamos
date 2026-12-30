/* On the Quest 2 Zink/Lepton path, the imported GLES array sometimes
 * has storage for just one eye. Keep Unity's multiview target private
 * and give SteamVR a single, side-by-side texture instead. */
#define EYE_IMAGES 8
struct gles_image { XrStructureType type; void *next; GLuint image; };
static struct {
   XrSwapchain handle;
   uint32_t width, height, count, head, pending, queue[EYE_IMAGES];
   GLuint src[EYE_IMAGES], dst[EYE_IMAGES];
} eyes;
static int pack_eyes;
static PFN_xrEnumerateSwapchainImages next_images;
static PFN_xrReleaseSwapchainImage next_release;
static PFN_xrEndFrame next_frame;
static PFN_xrDestroySwapchain next_delete;

static XRAPI_ATTR XrResult XRAPI_CALL images(XrSwapchain sc, uint32_t cap, uint32_t *n, XrSwapchainImageBaseHeader *out)
{
   XrResult r = next_images(sc, cap, n, out);
   if (XR_FAILED(r) || sc != eyes.handle || !cap || !out || !n) return r;
   if (!*n || *n > EYE_IMAGES || *n > cap)
      return XR_ERROR_RUNTIME_FAILURE;
   struct gles_image *img = (struct gles_image *)out;
   for (uint32_t i = 0; i < *n; ++i)
      if (img[i].type != XR_TYPE_SWAPCHAIN_IMAGE_OPENGL_ES_KHR)
         return XR_ERROR_RUNTIME_FAILURE;
   if (eyes.count && *n != eyes.count) return XR_ERROR_RUNTIME_FAILURE;
   if (!eyes.count) {
      GLint saved = 0;
      glGetIntegerv(GL_TEXTURE_BINDING_2D_ARRAY, &saved);
      glGenTextures(*n, eyes.src);
      for (uint32_t i = 0; i < *n; ++i) {
         eyes.dst[i] = img[i].image;
         glBindTexture(GL_TEXTURE_2D_ARRAY, eyes.src[i]);
         glTexStorage3D(GL_TEXTURE_2D_ARRAY, 1, GL_SRGB8_ALPHA8, eyes.width, eyes.height, 2);
         glTexParameteri(GL_TEXTURE_2D_ARRAY, GL_TEXTURE_MIN_FILTER, GL_LINEAR);
         glTexParameteri(GL_TEXTURE_2D_ARRAY, GL_TEXTURE_MAG_FILTER, GL_LINEAR);
      }
      glBindTexture(GL_TEXTURE_2D_ARRAY, saved);
      eyes.count = *n;
      eyes.head = eyes.pending = 0;
      __android_log_print(ANDROID_LOG_INFO,"q2quest","packed %u stereo targets %ux%u", *n, eyes.width, eyes.height);
   }
   for (uint32_t i = 0; i < *n; ++i) img[i].image = eyes.src[i];
   return r;
}

static XRAPI_ATTR XrResult XRAPI_CALL release_eye(XrSwapchain sc, const XrSwapchainImageReleaseInfo *info)
{
   if (sc != eyes.handle || !eyes.pending) return next_release(sc,info);
   uint32_t i = eyes.queue[eyes.head];
   if (i >= eyes.count) return XR_ERROR_RUNTIME_FAILURE;
   for (int eye = 0; eye < 2; ++eye)
      glCopyImageSubData(eyes.src[i], GL_TEXTURE_2D_ARRAY, 0, 0, 0, eye,
                         eyes.dst[i], GL_TEXTURE_2D, 0, eye * eyes.width, 0, 0,
                         eyes.width, eyes.height, 1);
   XrResult r = next_release(sc,info);
   if (XR_SUCCEEDED(r)) {
      eyes.head = (eyes.head + 1) % EYE_IMAGES;
      --eyes.pending;
   }
   return r;
}

static XRAPI_ATTR XrResult XRAPI_CALL frame(XrSession session, const XrFrameEndInfo *info)
{
   if (!eyes.handle || !info || !info->layerCount) return next_frame(session, info);
   if (!info->layers) return XR_ERROR_VALIDATION_FAILURE;
   if (info->layerCount > 64) return XR_ERROR_LAYER_LIMIT_EXCEEDED;
   const XrCompositionLayerBaseHeader *layers[64];
   XrCompositionLayerProjection projections[64];
   XrCompositionLayerProjectionView views[64][2];
   XrFrameEndInfo copy = *info;
   for (uint32_t i = 0; i < info->layerCount; ++i) {
      layers[i] = info->layers[i];
      if (!layers[i] || layers[i]->type != XR_TYPE_COMPOSITION_LAYER_PROJECTION) continue;
      projections[i] = *(const XrCompositionLayerProjection *)layers[i];
      if (projections[i].viewCount > 2 ||
          (projections[i].viewCount && !projections[i].views)) continue;
      int changed = 0;
      for (uint32_t v = 0; v < projections[i].viewCount; ++v) {
         views[i][v] = projections[i].views[v];
         XrSwapchainSubImage *sub = &views[i][v].subImage;
         if (sub->swapchain != eyes.handle) continue;
         if (sub->imageArrayIndex > 1) return XR_ERROR_INDEX_OUT_OF_RANGE;
         if (sub->imageRect.offset.x < 0 || sub->imageRect.offset.y < 0 ||
             sub->imageRect.extent.width <= 0 || sub->imageRect.extent.height <= 0 ||
             (uint32_t) sub->imageRect.extent.width > eyes.width ||
             (uint32_t) sub->imageRect.extent.height > eyes.height ||
             (uint32_t) sub->imageRect.offset.x > eyes.width - (uint32_t) sub->imageRect.extent.width ||
             (uint32_t) sub->imageRect.offset.y > eyes.height - (uint32_t) sub->imageRect.extent.height)
            return XR_ERROR_VALIDATION_FAILURE;
         sub->imageRect.offset.x += sub->imageArrayIndex * eyes.width;
         sub->imageArrayIndex = 0;
         changed = 1;
      }
      if (!changed) continue;
      projections[i].views = views[i];
      layers[i] = (const XrCompositionLayerBaseHeader *)&projections[i];
   }
   copy.layers = layers;
   return next_frame(session, &copy);
}

static XRAPI_ATTR XrResult XRAPI_CALL delete_eye(XrSwapchain sc)
{
   XrResult r = next_delete(sc);
   if (XR_SUCCEEDED(r)) {
      for (unsigned i = 0; i < plain_count; )
         if (plain[i] == sc) plain[i] = plain[--plain_count];
         else ++i;
      if (sc == eyes.handle) {
         if (eyes.count) glDeleteTextures(eyes.count, eyes.src);
         memset(&eyes,0,sizeof eyes);
      }
   }
   return r;
}
