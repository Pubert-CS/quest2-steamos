// SPDX-License-Identifier: MIT
/*
 * Shared memory between q2track_ossdk (Meta's libossdk client, a bionic process running inside the
 * Quest 2 island chroot) and driver_q2hmd_q1.so (glibc, inside vrserver on SteamOS).  The island
 * rbind-mounts host /dev at $R/dev, so /dev/shm is the same tmpfs on both sides.
 *
 * Modelled on Quest1-SteamOS's q1track_shm.h (nicolas-riera/Quest1-SteamOS, MIT, credit): one writer,
 * any number of readers; seqlock on `seq` (odd while writing, even when stable).  Plain C with
 * identical layout under bionic and glibc on aarch64.
 *
 * Poses are in libossdk's tracking space (metres, +Y up, -Z forward, quaternions x,y,z,w) and all
 * timestamps are CLOCK_MONOTONIC nanoseconds, as libossdk reports them.
 */
#pragma once

#include <stdint.h>

#define Q2OSSDK_SHM_PATH_DEFAULT "/dev/shm/q2ossdk"
#define Q2OSSDK_MAGIC 0x4f533251u /* "Q2OS" */
#define Q2OSSDK_VERSION 1u

/* RigidBodyTrackingData status bits (VrApi ovrTrackingStatus values) */
#define Q2OSSDK_ORI_TRACKED 0x1u
#define Q2OSSDK_POS_TRACKED 0x2u
#define Q2OSSDK_ORI_VALID 0x4u
#define Q2OSSDK_POS_VALID 0x8u

struct q2ossdk_pose {
	uint32_t valid;        /* +0x00 libossdk returned an Optional state (and its valid byte is set) */
	uint32_t status;       /* +0x04 Q2OSSDK_* bits */
	int64_t sample_ns;     /* +0x08 tracking sample time */
	int64_t predicted_ns;  /* +0x10 time the pose is predicted for */
	int64_t read_ns;       /* +0x18 daemon CLOCK_MONOTONIC time when this state was fetched */
	float orientation[4];  /* +0x20 x, y, z, w */
	float position[3];     /* +0x30 metres, tracking space */
	/* angular_velocity: HEAD in head-local frame (the gyro's), CONTROLLER in tracking space — as
	 * measured by Q1's Monado driver (quest1-monado.patch meta_push / meta_push_controller). */
	float angular_velocity[3];        /* +0x3c rad/s */
	float linear_velocity[3];         /* +0x48 m/s, tracking space */
	float angular_acceleration[3];    /* +0x54 */
	float linear_acceleration[3];     /* +0x60 */
	uint32_t _pad[1];                 /* +0x6c -> sizeof = 0x70 (112) */
};

struct q2ossdk_controller {
	uint64_t id;           /* +0x00 libossdk DeviceId, 0 = none */
	uint32_t connected;    /* +0x08 liveness-applied: seen in 6DoF and pose valid within 0.3 s */
	uint32_t buttons;      /* +0x0c raw OSSDK button bitmask (bit k = ButtonState slot k's low bit) */
	float trigger;         /* +0x10 0..1, pressed-positive (already 1 = pressed from libossdk) */
	float grip;            /* +0x14 0..1, pressed-positive */
	float stick_x;         /* +0x18 -1..1 */
	float stick_y;         /* +0x1c -1..1, +y up */
	float battery;         /* +0x20 0..1, < 0 = unknown */
	uint32_t type;         /* +0x24 InputHub DeviceDefinition model/type (+0x08), 4 = Jedi */
	uint32_t hand_raw;     /* +0x28 InputHub handedness (+0x10), for diagnostics */
	uint32_t touchpad_touch; /* +0x2c getTouchpadState byte0 ts_touch (when has_value), else 0 */
	struct q2ossdk_pose pose; /* +0x30 (8-aligned), sizeof 0x70 -> total 0xa0 (160) */
};

struct q2ossdk_shm {
	uint32_t magic;          /* +0x00 */
	uint32_t version;        /* +0x04 */
	volatile uint32_t seq;   /* +0x08 seqlock */
	uint32_t writer_pid;     /* +0x0c */
	int64_t update_ns;       /* +0x10 CLOCK_MONOTONIC time of this update */
	uint64_t updates;        /* +0x18 */
	float ipd;               /* +0x20 metres, 0 = unknown */
	uint32_t ipd_has_value;  /* +0x24 */
	uint32_t flags;          /* +0x28 bit0 = serve loop alive */
	uint32_t _pad0;          /* +0x2c */
	struct q2ossdk_pose head;                 /* +0x30 */
	struct q2ossdk_controller controller[2];  /* +0xa0 ([0] left, [1] right), size 0x140 -> end 0x1e0 */

	/* client (SteamVR driver) -> q2track_ossdk: haptics (amplitude 0..1 until haptic_until_ns) */
	volatile uint32_t haptic_seq[2];          /* +0x1e0 */
	float haptic_amplitude[2];                /* +0x1e8 */
	int64_t haptic_until_ns[2];               /* +0x1f0 */
	uint64_t haptic_calls[2];                 /* +0x200 daemon-side counters (diagnostics) */
	float last_haptic_amp[2];                 /* +0x210 */
	uint32_t _pad1[2];                        /* +0x218 -> sizeof = 0x220 (544) */
};

#ifdef __cplusplus
static_assert(sizeof(struct q2ossdk_pose) == 0x70, "q2ossdk_pose size");
static_assert(sizeof(struct q2ossdk_controller) == 0xa0, "q2ossdk_controller size");
static_assert(sizeof(struct q2ossdk_shm) == 0x220, "q2ossdk_shm size");
#else
_Static_assert(sizeof(struct q2ossdk_pose) == 0x70, "q2ossdk_pose size");
_Static_assert(sizeof(struct q2ossdk_controller) == 0xa0, "q2ossdk_controller size");
_Static_assert(sizeof(struct q2ossdk_shm) == 0x220, "q2ossdk_shm size");
#endif
