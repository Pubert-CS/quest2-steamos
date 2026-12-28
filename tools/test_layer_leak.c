// The VR display layer must leave nothing behind when SteamVR rebuilds its swapchain (desk-440): no thread, no file, no
// Vulkan object, and q2kmsd must see its connection end.  Runs on a PC with a pretend GPU driver and a pretend q2kmsd:
//   clang -w -Iimage/src/layer -I<Vulkan headers> tools/test_layer_leak.c -lpthread -o t && ./t
// (image/src/layer/q2warp_spv.h must exist: build-q2layer.yml shows the glslangValidator line)
#define connect fake_connect
#include "../image/src/layer/q2vrdisplay.c"
#undef connect
extern int socketpair(int, int, int, int *); extern long sendmsg(int, const void *, int); extern long recv(int, void *, size_t, int);
extern int dup2(int, int); extern int printf(const char *, ...); extern void exit(int);
#define CHECK(x, ...) do { if (!(x)) { printf("FAILED %s: ", #x); printf(__VA_ARGS__); printf("\n"); exit(1); } } while (0)

static int live, calls, fail_at;              // live objects; fail the Nth creating call
static int srv = -1, offer = 1;               // q2kmsd's end of the socket
struct obj { int fd; };
static VkResult make(uint64_t *out, int fd)
{
	if (++calls == fail_at) return VK_ERROR_OUT_OF_DEVICE_MEMORY;
	struct obj *o = malloc(sizeof *o); o->fd = fd; *out = (uint64_t)(uintptr_t)o; __atomic_add_fetch(&live, 1, __ATOMIC_SEQ_CST); return VK_SUCCESS;
}
static void drop(uint64_t h) { struct obj *o = (void *)(uintptr_t)h; if (!o) return; if (o->fd >= 0) close(o->fd); free(o); __atomic_sub_fetch(&live, 1, __ATOMIC_SEQ_CST); }
#define MK(n, T) static VkResult mk_##n(VkDevice d, const void *ci, const void *a, T *o) { return make((uint64_t *)o, -1); }
#define RM(n, T) static void rm_##n(VkDevice d, T o, const void *a) { drop((uint64_t)o); }
#define BOTH(n) MK(n, Vk##n) RM(n, Vk##n)
BOTH(Image) BOTH(Buffer) BOTH(Fence) BOTH(CommandPool) BOTH(Sampler) BOTH(ImageView) BOTH(DescriptorPool) BOTH(DescriptorSetLayout)
BOTH(PipelineLayout) BOTH(ShaderModule) RM(Pipeline, VkPipeline)
static VkResult mk_pipe(VkDevice d, VkPipelineCache c, uint32_t n, const void *ci, const void *a, VkPipeline *o) { return make((uint64_t *)o, -1); }
static VkResult mk_mem(VkDevice d, const VkMemoryAllocateInfo *ai, const void *a, VkDeviceMemory *o)
{
	const VkImportMemoryFdInfoKHR *im = ai->pNext;
	return make((uint64_t *)o, im && im->sType == VK_STRUCTURE_TYPE_IMPORT_MEMORY_FD_INFO_KHR ? im->fd : -1);
}
static void rm_mem(VkDevice d, VkDeviceMemory o, const void *a) { drop((uint64_t)o); }
static VkResult ok() { return VK_SUCCESS; }
static void none() {}
static void reqs(VkDevice d, uint64_t o, VkMemoryRequirements *r) { r->size = 4096; r->alignment = 4096; r->memoryTypeBits = 1; }
static VkResult mapmem(VkDevice d, VkDeviceMemory m, VkDeviceSize o, VkDeviceSize n, VkFlags f, void **p) { static char page[8192]; *p = page; return 0; }
static VkResult fdprops(VkDevice d, int t, int fd, VkMemoryFdPropertiesKHR *p) { p->memoryTypeBits = 1; return 0; }
static void layout(VkDevice d, VkImage i, const void *s, VkSubresourceLayout *l) { memset(l, 0, sizeof *l); l->rowPitch = 1440 * 4; }
static VkResult cmds(VkDevice d, const VkCommandBufferAllocateInfo *a, VkCommandBuffer *o) { for (uint32_t i = 0; i < a->commandBufferCount; i++) o[i] = (void *)&live; return 0; }

int fake_connect(int s, const void *sa, unsigned n)   // q2kmsd: "VRBUF 4 w h pitch size" + 4 dma-bufs
{
	int sv[2]; if (!offer || socketpair(1, 1, 0, sv)) return -1;
	dup2(sv[0], s); close(sv[0]); srv = sv[1];
	char t[64]; int l = snprintf(t, sizeof t, "VRBUF 4 1440 2748 5760 15828480\n");
	uint64_t cb[4] = { 0 }; struct q_iov io = { t, l }; struct q_msghdr m = { 0, 0, &io, 1, cb, 32, 0 };
	*(size_t *)cb = 32; ((int *)cb)[2] = 1; ((int *)cb)[3] = 1;
	for (int k = 0; k < 4; k++) ((int *)cb)[4 + k] = open("/dev/null", 0);
	CHECK(sendmsg(srv, &m, 0) == l, "sendmsg");
	for (int k = 0; k < 4; k++) close(((int *)cb)[4 + k]);
	return 0;
}
static int entries(const char *p) { void *d = opendir(p); int n = 0; while (readdir(d)) n++; closedir(d); return n; }

static void cycle(struct dev *d, const char *what, int kms, int hangup, int fail)
{
	int l0 = live, t0 = entries("/proc/self/task"), f0 = entries("/proc/self/fd");
	VkSwapchainCreateInfoKHR ci = { VK_STRUCTURE_TYPE_SWAPCHAIN_CREATE_INFO_KHR }; ci.minImageCount = 3; ci.imageExtent.width = 1440;
	ci.imageExtent.height = 2748; ci.imageFormat = VK_FORMAT_R8G8B8A8_SRGB; ci.imageArrayLayers = 1;
	VkSwapchainKHR s = 0; offer = kms; srv = -1; calls = 0; fail_at = fail;
	VkResult r = create_swapchain(d, &ci, &s);
	if (r == VK_SUCCESS) {
		if (kms && !fail) CHECK(sc_of(s)->kn == 4, "%s: zero-copy not on", what);
		if (hangup && srv >= 0) { close(srv); srv = -1; sleep_ns(20000000); }
		destroy_swapchain(d, sc_of(s));
		CHECK(!sc_of(s), "%s: handle still valid", what);
	} else CHECK(fail, "%s: create failed (%d)", what, r);
	if (srv >= 0) { char b[256]; long n; while ((n = recv(srv, b, sizeof b, 0x40 /*DONTWAIT*/)) > 0) {} CHECK(n == 0, "%s: q2kmsd still sees the connection", what); close(srv); }
	for (int k = 0; k < 100 && entries("/proc/self/task") != t0; k++) sleep_ns(1000000);   // a joined thread's entry goes a moment later
	CHECK(live == l0, "%s: %d Vulkan objects left", what, live - l0);
	CHECK(entries("/proc/self/task") == t0, "%s: %d threads left", what, entries("/proc/self/task") - t0);
	CHECK(entries("/proc/self/fd") == f0, "%s: %d files left", what, entries("/proc/self/fd") - f0);
}
int main(void)
{
	static struct inst in; static struct dev d; d.in = &in; d.dmabuf = 1; d.key = &d; d.queue = (void *)&live;
	setenv("Q2VR_STATUS", "0", 1);   // (that thread looks every 10 s)
	d.memprops.memoryTypeCount = 1; d.memprops.memoryTypes[0].propertyFlags = 15;
#define P(n, f) d.n = (void *)f;
	P(CreateImage, mk_Image) P(DestroyImage, rm_Image) P(CreateBuffer, mk_Buffer) P(DestroyBuffer, rm_Buffer) P(CreateFence, mk_Fence) P(DestroyFence, rm_Fence)
	P(CreateCommandPool, mk_CommandPool) P(DestroyCommandPool, rm_CommandPool) P(CreateSampler, mk_Sampler) P(DestroySampler, rm_Sampler)
	P(CreateImageView, mk_ImageView) P(DestroyImageView, rm_ImageView) P(CreateDescriptorPool, mk_DescriptorPool) P(DestroyDescriptorPool, rm_DescriptorPool)
	P(CreateDescriptorSetLayout, mk_DescriptorSetLayout) P(DestroyDescriptorSetLayout, rm_DescriptorSetLayout) P(CreatePipelineLayout, mk_PipelineLayout)
	P(DestroyPipelineLayout, rm_PipelineLayout) P(CreateShaderModule, mk_ShaderModule) P(DestroyShaderModule, rm_ShaderModule) P(CreateComputePipelines, mk_pipe)
	P(DestroyPipeline, rm_Pipeline) P(AllocateMemory, mk_mem) P(FreeMemory, rm_mem) P(GetImageMemoryRequirements, reqs) P(GetBufferMemoryRequirements, reqs)
	P(BindImageMemory, ok) P(BindBufferMemory, ok) P(MapMemory, mapmem) P(AllocateCommandBuffers, cmds) P(BeginCommandBuffer, ok) P(EndCommandBuffer, ok)
	P(CmdPipelineBarrier, none) P(CmdCopyImageToBuffer, none) P(CmdBindPipeline, none) P(CmdBindDescriptorSets, none) P(CmdDispatch, none) P(DeviceWaitIdle, ok)
	P(WaitForFences, ok) P(ResetFences, ok) P(GetMemoryFdPropertiesKHR, fdprops) P(GetImageSubresourceLayout, layout) P(AllocateDescriptorSets, ok) P(UpdateDescriptorSets, none)
	char mk[80]; int gone = 4000000;   // desk-441: whose shared textures may go (process numbers end at 4194304)
	snprintf(mk, sizeof mk, "exp_name:\tion-system-%d-game\n", getpid()); CHECK(!fdc_gone(mk), "%s", mk);
	CHECK(!fdc_gone("exp_name:\tion-system-1-steam\n"), "a running program's"); CHECK(!fdc_gone("exp_name:\tdrm\n"), "the display's");
	CHECK(fdc_gone("exp_name:\tion-system-1-vrlinkrunthread\n"), "vrlink's go while it runs");
	snprintf(mk, sizeof mk, "exp_name:\tion-system-%d-game\n", gone); CHECK(fdc_gone(mk), "%s", mk);
	{ int f0 = entries("/proc/self/fd"); CHECK(fdc_scan() == 0 && fdc_scan() == 0 && entries("/proc/self/fd") == f0, "%s", "nothing to let go"); }
	const char *tw = getenv("Q2VR_TW");   // run once without and once with Q2VR_TW=1 (the setting is read once per process)
	for (int k = 0; k < 10; k++) { cycle(&d, "SteamVR closes first", 1, 0, 0); cycle(&d, "q2kmsd closes first", 1, 1, 0); cycle(&d, "no q2kmsd", 0, 0, 0); }
	int n; for (n = 1; ; n++) { cycle(&d, "failed creation", 1, 0, n); if (calls < n) break; }
	printf("test_layer_leak: OK (Q2VR_TW=%s, 30 rebuilds, %d failure points)\n", tw ? tw : "0", n - 1);
	return 0;
}
