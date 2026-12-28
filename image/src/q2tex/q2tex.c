// q2tex: permanent Vulkan images for OpenVR overlays (up to SLOTS), updated in place.
// SetOverlayRaw makes SteamVR drop the old picture before the new one is loaded: the panel vanished for a frame at every
// change.  SetOverlayTexture with an image of our own does not.
//
// Built without a C library (symbols come from the process that loads it, which must load libvulkan.so.1 RTLD_GLOBAL first):
//   clang --target=aarch64-linux-gnu -O2 -fPIC -shared -nostdlib -fuse-ld=lld -Wl,-soname,libq2tex.so \
//         -ffreestanding -fno-stack-protector -I<vulkan headers> -o image/prebuilt/libq2tex.so image/src/q2tex/q2tex.c
#include <stdint.h>
#include <stddef.h>
#include <vulkan/vulkan_core.h>

void *memcpy(void *, const void *, size_t);
int strcmp(const char *, const char *);

typedef struct {   // vr::VRVulkanTextureData_t
  uint64_t image; VkDevice device; VkPhysicalDevice phys; VkInstance inst; VkQueue queue;
  uint32_t family, w, h, format, samples;
} VRTex;

static VkInstance inst; static VkPhysicalDevice phys; static VkDevice dev; static VkQueue queue; static uint32_t family;
#define SLOTS 4
static struct slot { VkImage image; VkBuffer stage; uint8_t *map; VkCommandPool pool; VkCommandBuffer cmd; VkFence fence; uint32_t w, h; int fresh; } S[SLOTS];
static VkExtensionProperties props[512];

static uint32_t pick(const char *const *want, uint32_t n, const char **out, uint32_t have) {
  uint32_t k = 0;
  for (uint32_t i = 0; i < n; i++)
    for (uint32_t j = 0; j < have; j++)
      if (!strcmp(want[i], props[j].extensionName)) { out[k++] = want[i]; break; }
  return k;
}
static uint32_t memtype(uint32_t bits, VkMemoryPropertyFlags f) {
  VkPhysicalDeviceMemoryProperties m; vkGetPhysicalDeviceMemoryProperties(phys, &m);
  for (uint32_t i = 0; i < m.memoryTypeCount; i++) if (bits >> i & 1 && (m.memoryTypes[i].propertyFlags & f) == f) return i;
  return ~0u;
}
#define T(x) do { VkResult r = (x); if (r) return -(__LINE__ * 1000) + (int)(r < 0 && r > -500 ? r : 0); } while (0)

static int open_device(void) {
  static const char *const ie[] = {"VK_KHR_get_physical_device_properties2", "VK_KHR_external_memory_capabilities",
    "VK_KHR_external_semaphore_capabilities", "VK_KHR_external_fence_capabilities"};
  static const char *const de[] = {"VK_KHR_external_memory", "VK_KHR_external_memory_fd", "VK_KHR_external_semaphore",
    "VK_KHR_external_semaphore_fd", "VK_KHR_external_fence", "VK_KHR_external_fence_fd", "VK_KHR_dedicated_allocation",
    "VK_KHR_get_memory_requirements2", "VK_EXT_external_memory_dma_buf", "VK_EXT_image_drm_format_modifier",
    "VK_KHR_image_format_list", "VK_KHR_bind_memory2", "VK_KHR_sampler_ycbcr_conversion", "VK_KHR_maintenance1",
    "VK_EXT_queue_family_foreign", "VK_KHR_timeline_semaphore"};
  const char *on[32]; uint32_t n = 512;
  vkEnumerateInstanceExtensionProperties(0, &n, props);
  VkApplicationInfo ai = {.sType = VK_STRUCTURE_TYPE_APPLICATION_INFO, .pApplicationName = "q2panel", .apiVersion = VK_API_VERSION_1_2};
  VkInstanceCreateInfo ic = {.sType = VK_STRUCTURE_TYPE_INSTANCE_CREATE_INFO, .pApplicationInfo = &ai,
    .enabledExtensionCount = pick(ie, sizeof ie / sizeof *ie, on, n), .ppEnabledExtensionNames = on};
  T(vkCreateInstance(&ic, 0, &inst));
  n = 1; VkResult e = vkEnumeratePhysicalDevices(inst, &n, &phys); if (e < 0 || !n) return -1;
  VkQueueFamilyProperties q[8]; n = 8; vkGetPhysicalDeviceQueueFamilyProperties(phys, &n, q);
  for (family = 0; family < n && !(q[family].queueFlags & VK_QUEUE_GRAPHICS_BIT); family++);
  if (family == n) return -2;
  n = 512; vkEnumerateDeviceExtensionProperties(phys, 0, &n, props);
  float one = 1;
  VkDeviceQueueCreateInfo qi = {.sType = VK_STRUCTURE_TYPE_DEVICE_QUEUE_CREATE_INFO, .queueFamilyIndex = family, .queueCount = 1, .pQueuePriorities = &one};
  VkPhysicalDeviceVulkan12Features f12 = {.sType = VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_VULKAN_1_2_FEATURES, .timelineSemaphore = 1};
  VkDeviceCreateInfo dc = {.sType = VK_STRUCTURE_TYPE_DEVICE_CREATE_INFO, .pNext = &f12, .queueCreateInfoCount = 1, .pQueueCreateInfos = &qi,
    .enabledExtensionCount = pick(de, sizeof de / sizeof *de, on, n), .ppEnabledExtensionNames = on};
  T(vkCreateDevice(phys, &dc, 0, &dev));
  vkGetDeviceQueue(dev, family, 0, &queue);
  return 0;
}

// Slot i becomes a w x h image.  0, or minus (line * 1000 + Vulkan error)
int q2tex_init(uint32_t i, uint32_t w, uint32_t h, VRTex *t) {
  if (i >= SLOTS || S[i].map) return -3;
  if (!queue) { int e = open_device(); if (e) return e; }
  struct slot *s = &S[i]; s->w = w; s->h = h;

  VkImageCreateInfo ii = {.sType = VK_STRUCTURE_TYPE_IMAGE_CREATE_INFO, .imageType = VK_IMAGE_TYPE_2D, .format = VK_FORMAT_B8G8R8A8_SRGB,
    .extent = {w, h, 1}, .mipLevels = 1, .arrayLayers = 1, .samples = 1, .tiling = VK_IMAGE_TILING_OPTIMAL,
    .usage = VK_IMAGE_USAGE_TRANSFER_SRC_BIT | VK_IMAGE_USAGE_TRANSFER_DST_BIT | VK_IMAGE_USAGE_SAMPLED_BIT};
  T(vkCreateImage(dev, &ii, 0, &s->image));
  VkMemoryRequirements mr; vkGetImageMemoryRequirements(dev, s->image, &mr);
  VkDeviceMemory mem;
  VkMemoryAllocateInfo ma = {.sType = VK_STRUCTURE_TYPE_MEMORY_ALLOCATE_INFO, .allocationSize = mr.size, .memoryTypeIndex = memtype(mr.memoryTypeBits, VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT)};
  T(vkAllocateMemory(dev, &ma, 0, &mem)); T(vkBindImageMemory(dev, s->image, mem, 0));
  VkBufferCreateInfo bi = {.sType = VK_STRUCTURE_TYPE_BUFFER_CREATE_INFO, .size = (VkDeviceSize)w * h * 4, .usage = VK_BUFFER_USAGE_TRANSFER_SRC_BIT};
  T(vkCreateBuffer(dev, &bi, 0, &s->stage)); vkGetBufferMemoryRequirements(dev, s->stage, &mr);
  ma.allocationSize = mr.size; ma.memoryTypeIndex = memtype(mr.memoryTypeBits, VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT | VK_MEMORY_PROPERTY_HOST_COHERENT_BIT);
  T(vkAllocateMemory(dev, &ma, 0, &mem)); T(vkBindBufferMemory(dev, s->stage, mem, 0)); T(vkMapMemory(dev, mem, 0, VK_WHOLE_SIZE, 0, (void **)&s->map));
  VkCommandPoolCreateInfo pi = {.sType = VK_STRUCTURE_TYPE_COMMAND_POOL_CREATE_INFO, .flags = VK_COMMAND_POOL_CREATE_RESET_COMMAND_BUFFER_BIT, .queueFamilyIndex = family};
  T(vkCreateCommandPool(dev, &pi, 0, &s->pool));
  VkCommandBufferAllocateInfo ca = {.sType = VK_STRUCTURE_TYPE_COMMAND_BUFFER_ALLOCATE_INFO, .commandPool = s->pool, .commandBufferCount = 1};
  T(vkAllocateCommandBuffers(dev, &ca, &s->cmd));
  VkFenceCreateInfo fi = {.sType = VK_STRUCTURE_TYPE_FENCE_CREATE_INFO, .flags = VK_FENCE_CREATE_SIGNALED_BIT};
  T(vkCreateFence(dev, &fi, 0, &s->fence));
  s->fresh = 1;
  *t = (VRTex){(uint64_t)s->image, dev, phys, inst, queue, family, w, h, ii.format, 1};
  return 0;
}

// The whole picture of slot i, BGRA rows of `stride` bytes.  Follow it with SetOverlayTexture.
int q2tex_update(uint32_t i, const uint8_t *src, uint32_t stride) {
  if (i >= SLOTS || !S[i].map) return -3;
  struct slot *s = &S[i];
  T(vkWaitForFences(dev, 1, &s->fence, 1, 1000000000ull)); T(vkResetFences(dev, 1, &s->fence));
  if (stride == s->w * 4) memcpy(s->map, src, (size_t)stride * s->h);
  else for (uint32_t y = 0; y < s->h; y++) memcpy(s->map + (size_t)y * s->w * 4, src + (size_t)y * stride, s->w * 4);
  VkCommandBufferBeginInfo b = {.sType = VK_STRUCTURE_TYPE_COMMAND_BUFFER_BEGIN_INFO, .flags = VK_COMMAND_BUFFER_USAGE_ONE_TIME_SUBMIT_BIT};
  T(vkBeginCommandBuffer(s->cmd, &b));
  VkImageMemoryBarrier m = {.sType = VK_STRUCTURE_TYPE_IMAGE_MEMORY_BARRIER, .srcAccessMask = s->fresh ? 0 : VK_ACCESS_TRANSFER_READ_BIT,
    .dstAccessMask = VK_ACCESS_TRANSFER_WRITE_BIT, .oldLayout = VK_IMAGE_LAYOUT_UNDEFINED, .newLayout = VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL,
    .srcQueueFamilyIndex = VK_QUEUE_FAMILY_IGNORED, .dstQueueFamilyIndex = VK_QUEUE_FAMILY_IGNORED, .image = s->image,
    .subresourceRange = {VK_IMAGE_ASPECT_COLOR_BIT, 0, 1, 0, 1}};
  vkCmdPipelineBarrier(s->cmd, VK_PIPELINE_STAGE_TRANSFER_BIT, VK_PIPELINE_STAGE_TRANSFER_BIT, 0, 0, 0, 0, 0, 1, &m);
  VkBufferImageCopy c = {.imageSubresource = {VK_IMAGE_ASPECT_COLOR_BIT, 0, 0, 1}, .imageExtent = {s->w, s->h, 1}};
  vkCmdCopyBufferToImage(s->cmd, s->stage, s->image, VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL, 1, &c);
  m.srcAccessMask = VK_ACCESS_TRANSFER_WRITE_BIT; m.dstAccessMask = VK_ACCESS_TRANSFER_READ_BIT;
  m.oldLayout = VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL; m.newLayout = VK_IMAGE_LAYOUT_TRANSFER_SRC_OPTIMAL;   // what OpenVR expects
  vkCmdPipelineBarrier(s->cmd, VK_PIPELINE_STAGE_TRANSFER_BIT, VK_PIPELINE_STAGE_TRANSFER_BIT, 0, 0, 0, 0, 0, 1, &m);
  T(vkEndCommandBuffer(s->cmd));
  VkSubmitInfo si = {.sType = VK_STRUCTURE_TYPE_SUBMIT_INFO, .commandBufferCount = 1, .pCommandBuffers = &s->cmd};
  T(vkQueueSubmit(queue, 1, &si, s->fence));
  s->fresh = 0;
  return 0;
}
