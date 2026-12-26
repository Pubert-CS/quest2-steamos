
// SteamOS holds a logind sleep inhibitor for the lifetime of the island.
// NativeWakeLock owns a shared_ptr. Keep its control block empty for the
// inline destructor. Retain per-object counts outside libc++ ownership.
typedef struct { void *ptr; void *control; } wake_handle;
static struct { wake_handle *owner; unsigned n; } votes[128];
static unsigned *wake_count(wake_handle *w) {
    for (unsigned i=0;i<128;i++) {
        wake_handle *expect=0;
        if (__atomic_compare_exchange_n(&votes[i].owner,&expect,w,0,5,5) || expect==w)
            return &votes[i].n;
    }
    return 0;
}
void _ZN3OVR2OS14NativeWakeLockC1ERKNSt3__112basic_stringIcNS2_11char_traitsIcEENS2_9allocatorIcEEEE(wake_handle *w, const void *name) {
    w->ptr=0; w->control=0;
    unsigned *n=wake_count(w);
    if (n) __atomic_store_n(n,0,5);
    emit(4,"q2wake","wake lock covered by SteamOS sleep inhibitor");
}
void _ZN3OVR2OS14NativeWakeLockC2ERKNSt3__112basic_stringIcNS2_11char_traitsIcEENS2_9allocatorIcEEEE(wake_handle *w, const void *name) {
    _ZN3OVR2OS14NativeWakeLockC1ERKNSt3__112basic_stringIcNS2_11char_traitsIcEENS2_9allocatorIcEEEE(w,name);
}
int _ZN3OVR2OS14NativeWakeLock7acquireEv(wake_handle *w) {
    unsigned *n=wake_count(w);
    if (n) __atomic_add_fetch(n,1,5);
    return 1;
}
int _ZN3OVR2OS14NativeWakeLock7releaseEb(wake_handle *w,int all) {
    unsigned *n=wake_count(w);
    if (n) {
        unsigned v=__atomic_load_n(n,5);
        while(v && !__atomic_compare_exchange_n(n,&v,all?0:v-1,0,5,5)) {}
    }
    return 1;
}
unsigned _ZN3OVR2OS14NativeWakeLock11getRefCountEv(wake_handle *w) {
    unsigned *n=wake_count(w);
    return n?__atomic_load_n(n,5):0;
}
int _ZN3OVR2OS14NativeWakeLock8isLockedEv(wake_handle *w) {
    return _ZN3OVR2OS14NativeWakeLock11getRefCountEv(w)!=0;
}

