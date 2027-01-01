# Quest 3S: run_vrlink.sh, which starts Valve's PC streaming client, reads this first. Log: /tmp/q3svrlink.log
Q=/usr/share/q3spcvr
export PATH=$Q/bin:$PATH VK_ICD_FILENAMES=/opt/q2gpu/share/vulkan/icd.d/freedreno_icd.aarch64.json LD_LIBRARY_PATH=/opt/steamvr/bin/linuxarm64
export STEAMVR_DISABLE_THREAD_WATCHDOGS=1 Q2VDEC_LOG=1 LD_PRELOAD=$Q/libq3vdec.so
unset Q2VR_LAYER
VRL=/tmp/q3svrlink.log; [ ! -f $VRL ] || mv -f $VRL $VRL.1
exec > $VRL 2>&1
# while this exists the headset driver and the menu know that a PC's picture is there (left Menu button = the PC's menu)
touch /dev/shm/q2pcvr.on; (unset LD_PRELOAD; while kill -0 $$ 2>/dev/null; do sleep 1; done; rm -f /dev/shm/q2pcvr.on) &
