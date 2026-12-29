/* The Quest OpenXR layer against a small pretend SteamVR.
 * clang --target=aarch64-linux-android30 -static -O1 -I<openxr include> tools/test_questlayer.c -o t -lm; runs on the headset's Linux too */
#include <assert.h>
#include <stdio.h>
#include "../image/src/questapk/q2quest.c"
#undef NDEBUG
int __android_log_print(int p, const char *t, const char *f, ...) { (void) p; (void) t; (void) f; return 0; }
void glEnable(GLenum x) { (void) x; }
void glDisable(GLenum x) { (void) x; }
#define CALL XRAPI_ATTR XrResult XRAPI_CALL
static unsigned copies, deleted, generated, gen_calls, delete_fail;
void glGetIntegerv(GLenum n, GLint *v) { assert(n == GL_TEXTURE_BINDING_2D_ARRAY); *v = 7; }
void glGenTextures(GLsizei n, GLuint *v) { ++gen_calls; generated += n; for (int i=0;i<n;i++) v[i]=100+i; }
void glBindTexture(GLenum t, GLuint v) { assert(t == GL_TEXTURE_2D_ARRAY); }
void glTexStorage3D(GLenum t, GLsizei levels, GLenum fmt, GLsizei w, GLsizei h, GLsizei d) {
   assert(t==GL_TEXTURE_2D_ARRAY && levels==1 && w==1024 && h==1216 && d==2 && fmt==GL_SRGB8_ALPHA8);
}
void glTexParameteri(GLenum t, GLenum p, GLint v) { assert(t == GL_TEXTURE_2D_ARRAY); }
void glDeleteTextures(GLsizei n, const GLuint *v) {
   assert(n==2 && v[0]==100 && v[1]==101); deleted += n;
}
void glCopyImageSubData(GLuint a, GLenum t, GLint l, GLint x, GLint y, GLint z,
                        GLuint b, GLenum u, GLint m, GLint dx, GLint dy, GLint dz,
                        GLsizei w, GLsizei h, GLsizei d) {
   assert(a==101 && b==91 && z==(int)copies && dx==z*1024 && w==1024 && h==1216 && d==1);
   assert(x==0 && y==0 && l==0 && m==0 && dy==0 && dz==0);
   assert(t==GL_TEXTURE_2D_ARRAY && u==GL_TEXTURE_2D);
   ++copies;
}
static int bad_image_type;
static CALL mock_images(XrSwapchain sc, uint32_t cap, uint32_t *n, XrSwapchainImageBaseHeader *out) {
   *n=2;
   if (cap) for (unsigned i=0;i<2;i++) {
      ((struct gles_image*)out)[i].type = bad_image_type && i==1 ? XR_TYPE_UNKNOWN : XR_TYPE_SWAPCHAIN_IMAGE_OPENGL_ES_KHR;
      ((struct gles_image*)out)[i].image=90+i;
   }
   return XR_SUCCESS;
}
static CALL mock_release(XrSwapchain sc, const XrSwapchainImageReleaseInfo *info) {
   assert(copies==2); return XR_SUCCESS;
}
static CALL mock_acquire(XrSwapchain sc, const XrSwapchainImageAcquireInfo *info, uint32_t *index) {
   *index=0; return XR_SUCCESS;
}
static CALL mock_delete(XrSwapchain sc) { return delete_fail ? XR_ERROR_RUNTIME_FAILURE : XR_SUCCESS; }
static CALL mock_swapchain(XrSession s, const XrSwapchainCreateInfo *info, XrSwapchain *out) {
   assert(info->width==2048 && info->height==1216 && info->arraySize==1 && info->format==GL_SRGB8_ALPHA8);
   *out=(XrSwapchain)3; return XR_SUCCESS;
}
static CALL mock_frame(XrSession s, const XrFrameEndInfo *info) {
   const XrCompositionLayerProjection *p=(void*)info->layers[0];
   for (int i=0;i<2;i++) {
      assert(p->views[i].subImage.imageArrayIndex==0);
      assert(p->views[i].subImage.imageRect.offset.x==5+i*1024);
   }
   assert(info->layers[1]->type==XR_TYPE_COMPOSITION_LAYER_QUAD);
   return XR_SUCCESS;
}
static CALL mock_frame_one(XrSession s, const XrFrameEndInfo *info) {
   const XrCompositionLayerProjection *p=(void*)info->layers[0];
   assert(p->viewCount==1 && p->views[0].subImage.imageArrayIndex==0);
   assert(p->views[0].subImage.imageRect.offset.x==5+1024);
   return XR_SUCCESS;
}
static void test_pack(void) {
   assert(json_true("{\"q2_pack_eyes\" : true}", "\"q2_pack_eyes\""));
   assert(json_true("{\"q2_pack_eyes\":true}", "\"q2_pack_eyes\""));
   assert(!json_true("{\"q2_pack_eyes\": false}", "\"q2_pack_eyes\""));
   assert(!json_true("{\"x\": \"q2_pack_eyes\"}", "\"q2_pack_eyes\""));
   eyes.handle=(XrSwapchain)3; eyes.width=1024; eyes.height=1216;
   next_images=mock_images; next_release=mock_release; next_frame=mock_frame;
   struct gles_image im[2]={{XR_TYPE_SWAPCHAIN_IMAGE_OPENGL_ES_KHR},{XR_TYPE_SWAPCHAIN_IMAGE_OPENGL_ES_KHR}};
   uint32_t n=0;
   assert(!images(eyes.handle,0,&n,NULL) && n==2 && !gen_calls);
   bad_image_type=1;
   assert(images(eyes.handle,2,&n,(void*)im)==XR_ERROR_RUNTIME_FAILURE && !gen_calls && !eyes.count);
   bad_image_type=0;
   assert(!images(eyes.handle,2,&n,(void*)im) && im[1].image==101 && gen_calls==1 && generated==2);
   assert(!images(eyes.handle,2,&n,(void*)im) && im[0].image==100 && im[1].image==101 && gen_calls==1);
   eyes.pending=1; eyes.queue[0]=1;
   assert(!release_eye(eyes.handle,NULL) && !eyes.pending && copies==2);
   XrCompositionLayerProjectionView v[2]={0};
   for (int i=0;i<2;i++) {
      v[i].subImage.swapchain=eyes.handle;
      v[i].subImage.imageArrayIndex=i;
      v[i].subImage.imageRect.offset.x=5;
      v[i].subImage.imageRect.extent.width=512;
      v[i].subImage.imageRect.extent.height=608;
   }
   XrCompositionLayerProjection p={.type=XR_TYPE_COMPOSITION_LAYER_PROJECTION,.viewCount=2,.views=v};
   XrCompositionLayerBaseHeader quad={.type=XR_TYPE_COMPOSITION_LAYER_QUAD};
   const XrCompositionLayerBaseHeader *layers[]={(void*)&p,&quad};
   XrFrameEndInfo info={.layerCount=2,.layers=layers};
   assert(!frame(NULL,&info) && v[1].subImage.imageArrayIndex==1 && v[1].subImage.imageRect.offset.x==5);
   v[0].subImage.imageRect.offset.x=1024;
   assert(frame(NULL,&info)==XR_ERROR_VALIDATION_FAILURE);
   v[0].subImage.imageRect.offset.x=5;
   next_frame=mock_frame_one;
   p.viewCount=1; v[0].subImage.imageArrayIndex=1;
   assert(!frame(NULL,&info) && v[0].subImage.imageArrayIndex==1 && v[0].subImage.imageRect.offset.x==5);
   p.viewCount=2; next_frame=mock_frame;
   /* create packs RGBA8 stereo into one wide sRGB texture; destroy clears both */
   pack_eyes=1; memset(&eyes,0,sizeof eyes); plain_count=0;
   next_swapchain=mock_swapchain; next_acquire=mock_acquire; next_delete=mock_delete;
   XrSwapchainCreateInfo ci={.type=XR_TYPE_SWAPCHAIN_CREATE_INFO,.width=1024,.height=1216,
      .format=GL_RGBA8,.sampleCount=1,.faceCount=1,.mipCount=1,.arraySize=2};
   XrSwapchain sc=0;
   assert(!create_swapchain(NULL,&ci,&sc) && sc==(XrSwapchain)3);
   assert(eyes.handle==(XrSwapchain)3 && eyes.width==1024 && eyes.height==1216);
   assert(plain_count==1 && plain[0]==(XrSwapchain)3);
   assert(!images(eyes.handle,2,&n,(void*)im) && im[0].image==100 && im[1].image==101);
   plain[plain_count++]=(XrSwapchain)99;
   delete_fail=1; assert(delete_eye(eyes.handle)==XR_ERROR_RUNTIME_FAILURE && eyes.handle==(XrSwapchain)3 && plain_count==2);
   delete_fail=0; assert(!delete_eye(eyes.handle) && !eyes.handle && !eyes.count && plain_count==1 && plain[0]==(XrSwapchain)99);
   assert(deleted==2);
   pack_eyes=0; plain_count=0; memset(&eyes,0,sizeof eyes);
   next_swapchain=NULL; next_acquire=NULL; next_delete=NULL;
   next_images=NULL; next_release=NULL; next_frame=NULL;
}
static char seen[4000]; static int spaces_made[8], made, floor_ok = 1, refuse_floor, applied, stopped, live = 1; static float levels[600];
static CALL f_props(XrInstance i, XrInstanceProperties *o) { (void) i; strcpy(o->runtimeName, "SteamVR/OpenXR"); return 0; }
static CALL f_space(XrSession s, const XrReferenceSpaceCreateInfo *i, XrSpace *o) { (void) s; int t = i->referenceSpaceType; (void) o;
   if (t > 3 && !(t == XR_REFERENCE_SPACE_TYPE_LOCAL_FLOOR_EXT && floor_ok)) return XR_ERROR_REFERENCE_SPACE_UNSUPPORTED; spaces_made[made++] = t; return 0; }
static CALL f_haptic(XrSession s, const XrHapticActionInfo *i, const XrHapticBaseHeader *h) { (void) s; (void) i; assert(live); assert(h->type == XR_TYPE_HAPTIC_VIBRATION);
   if (applied < 600) levels[applied++] = ((const XrHapticVibration *) h)->amplitude; return 0; }
static CALL f_stop(XrSession s, const XrHapticActionInfo *i) { (void) s; (void) i; stopped++; return 0; }
static CALL f_end(XrSession s) { (void) s; live = 0; return 0; }
static CALL f_destroy(XrInstance s) { (void) s; return 0; }
static CALL f_system(XrInstance i, XrSystemId d, XrSystemProperties *o) { (void) i; (void) d; (void) o; return 0; }
static CALL f_spaces(XrSession s, uint32_t n, uint32_t *c, XrReferenceSpaceType *o) { (void) s; *c = 3; for (unsigned i = 0; n && i < 3; i++) o[i] = i + 1; return 0; }
static CALL f_joints(XrHandTrackerEXT t, const XrHandJointsLocateInfoEXT *i, XrHandJointLocationsEXT *o) { (void) t; (void) i; (void) o; return 0; }
static CALL f_state(XrSwapchain s, XrSwapchainStateBaseHeaderFB *o) { (void) s; (void) o; return XR_ERROR_RUNTIME_FAILURE; }
static CALL f_proc(XrInstance i, const char *n, PFN_xrVoidFunction *o)
{
   (void) i;
#define F(name, f) if (!strcmp(n, name)) { *o = (PFN_xrVoidFunction) f; return 0; }
   F("xrGetInstanceProperties", f_props) F("xrCreateReferenceSpace", f_space) F("xrApplyHapticFeedback", f_haptic) F("xrStopHapticFeedback", f_stop)
   F("xrDestroySession", f_end) F("xrDestroyInstance", f_destroy) F("xrGetSystemProperties", f_system) F("xrEnumerateReferenceSpaces", f_spaces)
   F("xrLocateHandJointsEXT", f_joints) F("xrGetSwapchainStateFB", f_state)
   *o = NULL; return XR_ERROR_FUNCTION_UNSUPPORTED;
}
static CALL f_create(const XrInstanceCreateInfo *c, const XrApiLayerCreateInfo *l, XrInstance *o)
{
   (void) l; *seen = 0;
   for (unsigned i = 0; i < c->enabledExtensionCount; i++) {
      if (refuse_floor && !strcmp(c->enabledExtensionNames[i], "XR_EXT_local_floor")) return XR_ERROR_EXTENSION_NOT_PRESENT;
      strcat(strcat(seen, c->enabledExtensionNames[i]), " ");
   }
   *o = (XrInstance) 1; return 0;
}
static XrResult start(const char *const *names, unsigned n)
{
   XrApiLayerNextInfo next = { .nextGetInstanceProcAddr = f_proc, .nextCreateApiLayerInstance = f_create };
   strcpy(next.layerName, LAYER);
   XrApiLayerCreateInfo l = { .nextInfo = &next };
   XrInstanceCreateInfo c = { XR_TYPE_INSTANCE_CREATE_INFO, .enabledExtensionCount = n, .enabledExtensionNames = names };
   XrInstance i; made = 0; return create_instance(&c, &l, &i);
}
#define GET(type, var, name) type var = NULL; XrResult r_##var = get_proc((XrInstance) 1, name, (PFN_xrVoidFunction *) &var); (void) r_##var
static void pause_ms(int ms) { struct timespec t = { ms / 1000, ms % 1000 * 1000000L }; nanosleep(&t, NULL); }
int main(void)
{
   test_pack();
   /* SteamVR mode: nothing of it is switched on, the rest as before */
   const char *plain_names[] = { "XR_KHR_opengl_es_enable", "XR_EXT_local_floor" };
   assert(!start(plain_names, 2) && !strcmp(seen, "XR_KHR_opengl_es_enable XR_EXT_local_floor "));
   GET(PFN_xrSetColorSpaceFB, no, "xrSetColorSpaceFB"); assert(!no && r_no);
   GET(PFN_xrApplyHapticFeedback, direct, "xrApplyHapticFeedback"); assert(direct == f_haptic);
   /* Oculus mode: ours are kept from SteamVR, the floor space is added */
   const char *names[EXTRAS + 1]; memcpy(names, extras, sizeof extras); names[EXTRAS] = "XR_KHR_opengl_es_enable";
   refuse_floor = 1; assert(!start(names, EXTRAS + 1) && !strcmp(seen, "XR_KHR_opengl_es_enable "));
   refuse_floor = 0; assert(!start(names, EXTRAS + 1) && !strcmp(seen, "XR_KHR_opengl_es_enable XR_EXT_local_floor "));
   XrSession s = (XrSession) 7; XrSpace sp;
   GET(PFN_xrCreateReferenceSpace, mk, "xrCreateReferenceSpace");
   XrReferenceSpaceCreateInfo ci = { XR_TYPE_REFERENCE_SPACE_CREATE_INFO, .referenceSpaceType = SPACE_RAW_OCULUS };
   assert(!mk(s, &ci, &sp) && spaces_made[0] == XR_REFERENCE_SPACE_TYPE_STAGE); ci.referenceSpaceType = SPACE_LOCAL_FLOOR_OCULUS;
   assert(!mk(s, &ci, &sp) && spaces_made[1] == XR_REFERENCE_SPACE_TYPE_LOCAL_FLOOR_EXT); floor_ok = 0;
   assert(!mk(s, &ci, &sp) && spaces_made[2] == XR_REFERENCE_SPACE_TYPE_STAGE);
   GET(PFN_xrEnumerateReferenceSpaces, ls, "xrEnumerateReferenceSpaces"); uint32_t n; XrReferenceSpaceType got[5];
   assert(!ls(s, 0, &n, NULL) && n == 5 && ls(s, 4, &n, got) == XR_ERROR_SIZE_INSUFFICIENT && !ls(s, 5, &n, got) && got[2] == 3 && got[4] == SPACE_LOCAL_FLOOR_OCULUS);
   XrTime t; struct timespec ts = { 5, 7 };
   assert(!time_from_timespec(0, &ts, &t) && t == 5000000007LL && !time_to_timespec(0, t, &ts) && ts.tv_sec == 5 && ts.tv_nsec == 7 && time_to_timespec(0, 0, &ts));
   GET(PFN_xrEnumerateColorSpacesFB, lc, "xrEnumerateColorSpacesFB"); XrColorSpaceFB cs[2]; assert(!lc(s, 0, &n, NULL) && n == 2 && !lc(s, 2, &n, cs) && cs[1] == XR_COLOR_SPACE_QUEST_FB);
   XrSystemColorSpacePropertiesFB cp = { XR_TYPE_SYSTEM_COLOR_SPACE_PROPERTIES_FB }; XrSystemProperties pr = { XR_TYPE_SYSTEM_PROPERTIES, &cp };
   GET(PFN_xrGetSystemProperties, gp, "xrGetSystemProperties"); assert(!gp((XrInstance) 1, 1, &pr) && cp.colorSpace == XR_COLOR_SPACE_QUEST_FB);
   struct sampler sm = { XR_TYPE_SWAPCHAIN_STATE_SAMPLER_OPENGL_ES_FB }; XrSwapchainStateBaseHeaderFB other = { XR_TYPE_UNKNOWN };
   GET(PFN_xrGetSwapchainStateFB, gs, "xrGetSwapchainStateFB"); assert(!gs(0, (XrSwapchainStateBaseHeaderFB *) &sm) && sm.min == GL_LINEAR && gs(0, &other));
   GET(PFN_xrUpdateSwapchainFB, us, "xrUpdateSwapchainFB"); assert(!us);   /* SteamVR without it */
   /* hands: thumb and index together, pointing along -Z turned to +X */
   XrHandJointLocationEXT j[XR_HAND_JOINT_COUNT_EXT]; memset(j, 0, sizeof j);
   for (int i = 0; i < XR_HAND_JOINT_COUNT_EXT; i++) { j[i].locationFlags = 15; j[i].pose.orientation.w = 1; j[i].pose.position.x = i * 0.1f; }
   j[XR_HAND_JOINT_INDEX_TIP_EXT].pose.position = j[XR_HAND_JOINT_THUMB_TIP_EXT].pose.position; j[0].pose.orientation = (XrQuaternionf) { 0, -sqrtf(.5f), 0, sqrtf(.5f) };
   XrHandTrackingAimStateFB aim = { XR_TYPE_HAND_TRACKING_AIM_STATE_FB }; XrHandJointLocationsEXT hl = { XR_TYPE_HAND_JOINT_LOCATIONS_EXT, &aim, 1, XR_HAND_JOINT_COUNT_EXT, j };
   GET(PFN_xrLocateHandJointsEXT, lj, "xrLocateHandJointsEXT"); assert(!lj(0, NULL, &hl));
   assert(aim.status == (3 | 4) && aim.pinchStrengthIndex == 1 && aim.pinchStrengthRing == 0 && fabsf(aim.aimPose.position.x - .05f) < 1e-4f && fabsf(aim.aimPose.position.z) < 1e-4f);
   hl.isActive = 0; assert(!lj(0, NULL, &hl) && !aim.status);
   /* vibration: rising envelope, samples, stop, and silence after the session has gone */
   GET(PFN_xrApplyHapticFeedback, ap, "xrApplyHapticFeedback"); GET(PFN_xrStopHapticFeedback, st, "xrStopHapticFeedback"); GET(PFN_xrDestroySession, ds, "xrDestroySession");
   XrHapticActionInfo ai = { XR_TYPE_HAPTIC_ACTION_INFO, NULL, (XrAction) 3, 0 }; float up[5] = { .2f, .4f, .6f, .8f, 2 };
   XrHapticAmplitudeEnvelopeVibrationFB en = { XR_TYPE_HAPTIC_AMPLITUDE_ENVELOPE_VIBRATION_FB, NULL, 100000000, 5, up };
   applied = 0; assert(!ap(s, &ai, (XrHapticBaseHeader *) &en)); pause_ms(200);
   assert(applied == 6 && levels[0] == 0 && levels[1] == .2f && levels[4] == .8f && levels[5] == 1);
   float wave[400]; for (int i = 0; i < 400; i++) wave[i] = .5f * sinf(i * 6.2831853f / 20); uint32_t used = 0;
   XrHapticPcmVibrationFB pc = { XR_TYPE_HAPTIC_PCM_VIBRATION_FB, NULL, 400, wave, 2000, XR_FALSE, &used };
   applied = 0; assert(!ap(s, &ai, (XrHapticBaseHeader *) &pc) && used == 400); pc.append = XR_TRUE; assert(!ap(s, &ai, (XrHapticBaseHeader *) &pc)); pause_ms(500);
   assert(applied == 22 && fabsf(levels[10] - .5f) < .01f);
   pc.bufferSize = 0; assert(ap(s, &ai, (XrHapticBaseHeader *) &pc) == XR_ERROR_VALIDATION_FAILURE); pc.bufferSize = 400;
   applied = 0; ap(s, &ai, (XrHapticBaseHeader *) &pc); pause_ms(50); st(s, &ai); int k = applied; pause_ms(100); assert(applied == k && k < 8);
   ap(s, &ai, (XrHapticBaseHeader *) &pc); ds(s); pause_ms(100);   /* f_haptic asserts */
   puts("questlayer: ok"); return 0;
}
