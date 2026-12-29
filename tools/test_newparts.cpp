// desk-455, for tools/test_newparts.py: the driver's settings page, play area, battery line and vibration with a make-believe SteamVR.
// Its files are looked up under $T.
extern "C" int real_open(const char *, int, ...) __asm__("open"); extern "C" int real_rename(const char *, const char *) __asm__("rename");
#define open t_open
#define rename t_rename
#include "../image/src/hmd/driver_q2hmd.cpp"
#undef open
#undef rename
extern "C" int printf(const char *, ...); extern "C" int fflush(void *);
static const char *under(const char *p) { static char b[2][400]; static int n; n ^= 1; snprintf(b[n], 400, "%s%s", getenv("T"), p); return b[n]; }
extern "C" int t_open(const char *p, int f, ...) { return real_open(under(p), f, 0600); }
extern "C" int t_rename(const char *a, const char *b) { printf("asked\n"); return real_rename(under(a), under(b)); }
static int hz_ = 72, area_ = 0, restart_ = 0; static const char *style_ = "steam";
struct Set : IVRSettings {
	const char *GetSettingsErrorNameFromEnum(EVRSettingsError) override { return ""; }
	void SetBool(const char *, const char *, bool, EVRSettingsError *) override {}
	void SetInt32(const char *, const char *k, int32_t v, EVRSettingsError *) override { printf("set %s %d\n", k, v); if (!strcmp(k, "restartNow")) restart_ = v; }
	void SetFloat(const char *, const char *, float, EVRSettingsError *) override {}
	void SetString(const char *, const char *k, const char *v, EVRSettingsError *) override { printf("set %s %s\n", k, v); }
	bool GetBool(const char *, const char *, EVRSettingsError *) override { return false; }
	int32_t GetInt32(const char *s, const char *k, EVRSettingsError *) override { return strcmp(s, "driver_q2hmd") ? -1 : !strcmp(k, "refreshRate") ? hz_ : !strcmp(k, "playArea") ? area_ : restart_; }
	float GetFloat(const char *, const char *, EVRSettingsError *) override { return 0; }
	void GetString(const char *, const char *, char *v, uint32_t n, EVRSettingsError *) override { snprintf(v, n, "%s", style_); }
	void RemoveSection(const char *, EVRSettingsError *) override {}
	void RemoveKeyInSection(const char *, const char *, EVRSettingsError *) override {}
};
struct Props : IVRProperties {
	ETrackedPropertyError ReadPropertyBatch(PropertyContainerHandle_t, PropertyRead_t *, uint32_t) override { return TrackedProp_Success; }
	ETrackedPropertyError WritePropertyBatch(PropertyContainerHandle_t, PropertyWrite_t *w, uint32_t) override {
		if (w->unTag == k_unStringPropertyTag) printf("prop %d %s\n", w->prop, (char *)w->pvBuffer);
		else if (w->unTag == k_unFloatPropertyTag) printf("prop %d %.2f\n", w->prop, *(float *)w->pvBuffer);
		else if (w->unTag == k_unUint64PropertyTag) printf("prop %d %lu\n", w->prop, *(uint64_t *)w->pvBuffer);
		else printf("prop %d %d\n", w->prop, *(char *)w->pvBuffer);
		return TrackedProp_Success; }
	const char *GetPropErrorNameFromEnum(ETrackedPropertyError) override { return ""; }
	PropertyContainerHandle_t TrackedDeviceToPropertyContainer(TrackedDeviceIndex_t) override { return 1; }
};
static Q2Hmd *h; static void step(const char *what, int n) { printf("== %s\n", what); while (n--) h->PollPage(); }
int main()
{
	static Set s; static Props p; g_set = &s; g_props = &p; h = new Q2Hmd; h->cont = 1;
	step("start", 8);                                       // nothing was chosen: nothing is asked for
	hz_ = 90; step("90 Hz", 3); style_ = "quest"; step("quest", 3);
	restart_ = 1; step("restart", 6);
	area_ = 3; step("area", 2); area_ = 0; step("area off", 2);
	step("quiet", 30);
	static Q2Ctl l(0), r(1); g_ctldev[0] = &l; g_ctldev[1] = &r; l.cont = 11; l.hapt = 21; r.cont = 12; r.hapt = 22;
	VREvent_HapticVibration_t v = { 12, 22, 0.001f, 100, 1.7f }; haptic(v); v.containerHandle = 11; v.componentHandle = 21; v.fDurationSeconds = 9; v.fAmplitude = 0.5f; haptic(v);
	v.containerHandle = 77; v.componentHandle = 78; haptic(v);   // another device's
	printf("== now\nnow %ld\n", mono_ns()); fflush(0); return 0;
}
