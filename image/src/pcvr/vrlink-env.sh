# sourced by /opt/steamvr/tools/vrlink/bin/linuxarm64/run_vrlink.sh (Valve's PC streaming client) while /var/lib/q2/pcvr exists:
# the Quest's video decoder behind the interface vrlink knows (libq2vdec.so), our GPU driver, and vrdevice_path for this kernel.
Q=/usr/share/q2pcvr
export PATH=$Q/bin:$PATH
export VK_ICD_FILENAMES=/opt/q2gpu/share/vulkan/icd.d/freedreno_icd.aarch64.json LD_LIBRARY_PATH=/opt/steamvr/bin/linuxarm64
export STEAMVR_DISABLE_THREAD_WATCHDOGS=1 Q2VDEC_LOG=1
unset Q2VR_LAYER
VRL=/tmp/q2vrlink.log; [ -f $VRL ] && mv -f $VRL $VRL.1
exec > $VRL 2>&1
export LD_PRELOAD=$Q/libq2vdec.so
# Steam lists every address of the PC (-c ...), and vrlink takes the one that answers first, often Wi-Fi.  With the PC on the
# USB cable (q2usbnet): only that one.
if ip neigh show 10.86.200.234 dev usb0 2>/dev/null | grep -q lladdr; then
  A=(-c 10.86.200.234); P=""
  for a in "$@"; do [ "$a" = "-c" ] || [ "$P" = "-c" ] || A+=("$a"); P="$a"; done
  set -- "${A[@]}"; echo "q2: streaming over the USB cable"
  # vrlink also used Wi-Fi, and a part of every picture came that way, late.  It only sees the cable, and the PC only there.
  export Q2NET=usb0 Q2PC=10.86.200.234
else echo "q2: no PC on the USB cable, streaming over the network"; fi
