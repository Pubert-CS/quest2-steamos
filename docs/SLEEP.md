# Sleep and standby on Quest 2 (hollywood)

**Status: experimental.** Default boot behavior is unchanged and safe: sleep is refused, a tap on the power button opens
the SteamVR menu (held for 2 s: the port's power menu; for 8 s: forced power-off), and tracking keeps its block sleep inhibitor.

Three independent layers refuse sleep by default:

1. `/etc/systemd/sleep.conf.d/q2-nosuspend.conf` sets `AllowSuspend=no` (written by `init` unless opted in).
2. `q2kmsd` (`q2kms serve`) masks `sleep.target` and `suspend.target` at runtime so SDE never suspends the DSI panel and
   brings it back with different device-tree timing.
3. `q2island.sh` wraps Meta's tracking stack in `systemd-inhibit --what=sleep --mode=block --who=q2island --why=tracking`.

`q2sleep` and the staged flags below lift those layers **only when explicitly opted in**. Default installs behave exactly
as before.

## Modes

### 1. Safe awake standby (`sleepstandby`, or manual `sudo q2sleep standby`)

Never writes `/sys/power/state`; the kernel never suspends. The CPU, `q2island` tracking and Steam stay running.

- `q2kmsd` receives `PAUSE` on `/run/q2kms-ctl.sock` and commits `FB_ID=0, CRTC_ID=0` on display planes only (`flags=0`,
  no `ALLOW_MODESET`, no `CRTC_ACTIVE`/`MODE_ID` change). Because the CRTC and panel timing stay active there is no DSI
  off/on cycle and no dtbo timing switch. While blanked `q2kmsd` refuses `HZ` and new VR connections and answers `S k`
  (skipped) to `F k` frame submissions so the compositor's buffer pool never stalls.
- Default audio sink is muted only if it was unmuted (`pactl` as `steamos`), and unmuted on wake only if we muted it
  (opt out entirely with `/var/lib/q2/sleepnomute`).
- `/run/q2sleep/ignore` contains the active `q2sleep` PID. `q2buttons` validates that PID and its `/proc/<pid>/cmdline`,
  so the marker remains valid throughout a multi-minute frozen suspend but stops working immediately when `q2sleep`
  exits or is killed (including `SIGKILL`). While active, `q2buttons` clears all held-button and long-press timers so a
  press begun before sleep cannot fire during or after wake. Keeping the marker briefly after screen restore stops the
  wake press from also opening Steam's power menu or triggering long-press actions on release.
  Only the forced power-off (power held for 8 s) keeps working.
- Wake sources: power or volume button **press** (`val == 1`, after a 2 s minimum dwell), `sudo q2sleep wake` (or
  `touch /run/q2sleep/wake`), `SIGTERM` (e.g. `systemctl stop systemd-suspend.service`), or timeout (`sleeptimeout`,
  default 600 s, clamped 15..3600 s). Panel restore (`ON`), audio restore, cooldown and flag cleanup all run in `finally`.
- `q2sleep` holds a non-blocking `flock` on `/run/q2sleep.lock` so a manual run and a logind-triggered run cannot overlap.

When booted with `/var/lib/q2/sleepstandby`:
- `q2-nosuspend.conf` is removed and `q2-sleep-test.conf` sets `AllowSuspend=yes` (hibernate off, `SuspendState=mem`,
  `MemorySleepMode=deep`), and a `systemd-suspend.service.d/q2-sleep.conf` drop-in resets `ExecStart=` and runs
  `/usr/bin/q2sleep systemd` with `TimeoutStartSec=86400` (so systemd's default 90 s start timeout never kills standby).
- `q2kmsd` does not mask `sleep.target`/`suspend.target` (hibernate targets stay masked) and clears stale `/run` masks.
- `q2island.sh` omits its `systemd-inhibit` wrapper (it was launched with the flag present) so logind's `Suspend` and
  Steam's power-menu Sleep reach `systemd-suspend.service`. `q2sleep systemd` itself still refuses if no flag is present.

If you create `/var/lib/q2/sleepstandby` after boot, restart `q2-island.service` (or reboot) to drop the old island
inhibitor and unmask the targets. Or simply run `sudo q2sleep standby` directly over serial - it needs neither flags
nor inhibitor changes.

The main driver's 2.10 image (`tools/package_main_210.py`) keeps the released tracker scripts, so its inhibitor always
holds and the Sleep button does nothing there; `sudo q2sleep standby` works.

### RAM-only environment overrides (zero persistent `/var/lib/q2` flag writes)

For direct root runs over serial/SSH (`q2sleep standby` or `q2sleep deep`), these environment variables act like the
matching `/var/lib/q2` flags for that single run only:

- `Q2SLEEP_TIMEOUT=<seconds>` (still clamped: standby 15..3600, deep 20..1800)
- `Q2SLEEP_MODE=deep|s2idle`
- `Q2SLEEP_PROX=1` (arm proximity wake via `powerstate0` + `persist` cal)
- `Q2SLEEP_SLEEPBT_OFF=1` (detach/re-attach BT UART around deep test)
- `Q2SLEEP_NOBT=1` (skip BT re-attach even if BT was stopped)
- `Q2SLEEP_NOMUTE=1` (skip audio mute in standby)

Example (unplug USB-C after typing, or run with a delayed start):
`sudo Q2SLEEP_TIMEOUT=60 q2sleep deep` or `sudo Q2SLEEP_PROX=1 Q2SLEEP_TIMEOUT=90 q2sleep deep`.
`q2sleep systemd` (logind path) deliberately ignores these env vars and requires the real file flags.

### 2. Experimental deep suspend (`allowsuspend` without `sleepstandby`, or manual `sudo q2sleep deep`)

**UNVERIFIED on hardware. Never flash an image for deep tests - use RAM-only `fastboot boot`.**

`q2sleep deep` performs real kernel `mem` suspend through `/usr/lib/systemd/systemd-sleep suspend`:

1. Preflight (before stopping tracking; any failure exits cleanly with `rc=2` without suspending):
   - checks `/sys/power/state` offers `mem`, `/sys/power/mem_sleep` offers `deep` (or `s2idle` from `sleepmode`), `/sys/power/autosleep` is `off`, and `systemd-sleep` exists;
   - refuses if `q2-testguard.service` is active (`q2_test=1` boots): its 90 s D-state watchdog could sysrq-reboot after a suspend;
   - checks for open `/dev/ttyHS*` file descriptors (`q2btattach` holds `/dev/ttyHS0` open forever after `TIOCSETD`):
     kernel `qcom_geni_serial_sys_suspend_noirq` returns `-EBUSY` when `state->pm_state == UART_PM_STATE_ON`, which aborts
     suspend at `suspend_noirq`. Without `sleepbt_off` deep refuses with instructions. For RAM tests with zero BT cleanup
     needed, `Q2SLEEP_SLEEPBT_OFF=1` is the no-persistent-file option. (`/var/lib/q2/nobt` also keeps `ttyHS0` closed, but
     `/usr/bin/q2bt` only checks it when BT starts (`init:6766`), so adding it after boot does not close an already-open
     `ttyHS0`; it persists across reboots until deleted.) With `sleepbt_off` it stops `bluetooth.service` and SIGTERM/SIGKILLs `ttyHS*` holders
     until UART fds are verified closed (refuses `rc=2` if still open). On resume it restarts `q2btattach /dev/ttyHS0 8`
     directly (best-effort, never `q2bt`, avoiding `q2bt.lock` and the `desk-349` Wi-Fi/BT wake freeze path) and starts
     `bluetooth.service`, unless `nobt` is set.
   - selects `MemorySleepMode` in `/sys/power/mem_sleep` and verifies `[mode]` read-back (restored to its previous value
     in `finally`) and writes a temporary `/run/systemd/sleep.conf.d/zz-q2sleep.conf` (`AllowSuspend=yes`, `SuspendState=mem`,
     `MemorySleepMode=<mode>`; `q2-nosuspend.conf` sets only `AllowSuspend*`/`AllowHibernation*`/`AllowSuspendThenHibernate*`
     and never overrides `SuspendState`/`MemorySleepMode`; `zz-q2sleep.conf` is deleted in `finally`).
   - logs `/sys/power/wake_lock`, `/sys/power/wakeup_count` and `/sys/power/suspend_stats/*` before suspend.
2. Arms the **RTC self-wake safety timer** on `rtc0` (`/sys/class/rtc/rtc0/wakealarm`: write `0` to clear any existing
   alarm, then `+N` seconds so it uses the RTC hardware clock directly and is immune to wall-clock skew; read-back must
   be non-empty/enabled. Fallback: `/dev/rtc0` `RTC_WKALM_SET` / `RTC_WKALM_RD` ioctls verified by `RTC_WKALM_RD`).
   Default timeout: `sleeptimeout` or 120 s (clamped 20..1800 s). **Deep refuses to suspend if no RTC alarm can be armed
   and verified.** The alarm is always cleared in `finally`.
3. Stops `q2-island.service` cleanly (`systemctl stop`, up to 85 s vs unit `TimeoutStopSec=60`). This closes SyncBoss
   stream handles and `powerstate0`, runs `q2island-inner` cleanup (read-only unmounts and loop/dm detach) and powers
   down the MCU cleanly. With `streaming_client_count == 0` across suspend, kernel `syncboss_suspend` and
   `do_syncboss_resume_work` do no stream restart.
4. Optional `/var/lib/q2/sleepprox` (proximity wake):
   - Reads `PROX_PS_CAL_VERSION`, `PROX_PS_CANC`, `PROX_PS_THDL`, `PROX_PS_THDH` from `persist` via `losetup -r -f --show`
     and `mount -t ext4 -o ro,noload`, validating each is 1..15 bytes of decimal u32 like kernel `read_cal_int`. Unmounts
     and detaches the loop immediately - nothing from `persist` stays mounted during suspend.
   - If calibration is missing or invalid it **does not open `powerstate0`** (so the kernel's sticky `prox_cal_read_attempted`
     flag is not poisoned for this boot) and falls back to power-button + RTC wake.
   - Temporarily sets `/sys/class/firmware/timeout` to 30 (restored right after `open()`), serves only those 4 names via
     `/sys/class/firmware/*/loading`+`data` (everything else gets `-1`), and opens `/dev/syncboss_powerstate0`. On hollywood
     (`hollywood-syncboss.dtsi:186-189` sets `meta,syncboss-has-prox` and omits `meta,syncboss-has-no-prox-on-enable`, so
     `requires_prox_on_enable == true`, `syncboss_powerstate.c:209-231,521-527`) that first open calls `enable_mcu` (regulators
     on, `mcu_client_count` 0->1), loads cal once (`prox_cal_read_attempted` latches only after our validated values are
     served), briefly enables stream to push prox config/cal + `PROX_ENABLE` and disables stream again (`disable_stream`
     sends the MCU sleep command and waits for sleep, leaving `streaming_client_count == 0` and `mcu_client_count == 1` so
     regulators stay on while the MCU sleeps with prox wake armed). Our fd stays open across suspend with
     `streaming_client_count == 0` and no SyncBoss lock held. On resume the fd is closed **before** restarting island so
     prox is disabled and the MCU resets/powers down cleanly first.
5. Runs `systemd-sleep suspend` (runs `/usr/lib/systemd/system-sleep` hooks including `00-ledcontrol.sh` and writes `mem`
   to `/sys/power/state`). On return it logs `systemd-sleep` rc/stdout/stderr, `suspend_stats` deltas, and kernel PM/wake
   `dmesg` lines to `/var/log/q2/sleep-dmesg.txt`.
6. Restore in `finally` (each step isolated): clear RTC alarm; close prox fd; restore `mem_sleep`; remove runtime
   drop-in; best-effort BT re-attach if `sleepbt_off` was used; if island was stopped by us, remove `/run/q2island.done`
   (**required** - `q2island-wait` exits 0 immediately when that file exists) and `systemctl start --no-block
   q2-island.service`; keep button-ignore for 1.5 s cooldown, then remove `/run/q2sleep/ignore`.

In deep mode `q2sleep` does **not** pre-blank `q2kmsd` planes: SDE KMS's own `sde_kms_pm_suspend` / `sde_kms_pm_resume`
saves and restores the DRM state via `drm_atomic_helper_duplicate_state` / `commit_duplicated_state`.

### Wake sources for deep sleep (kernel facts on 5cbc)

- **Power button**: `qpnp-power-on.c` calls `enable_irq_wake(cfg->state_irq)` at probe (line 1352) and `device_init_wakeup`
  (line 1741). Wake IRQs armed during suspend call `pm_system_irq_wakeup` -> `pm_system_wakeup` (`kernel/irq/pm.c:23`).
- **RTC alarm**: `rtc-pm8xxx.c` calls `device_init_wakeup` (line 534) and `enable_irq_wake` in suspend;
  `pm8xxx_rtc_set_alarm` writes PMIC alarm registers and `alarm_en` directly.
- **Proximity (optional, `sleepprox`)**: SyncBoss `ready-gpios` IRQ has `irq_set_irq_wake(ready_irq, 1)` and
  `device_init_wakeup` (`syncboss_spi_core.c:2016,2036`), `isr_data_ready` calls `pm_wakeup_event` (line 1680). Note
  `eat_prox_on_events` (`syncboss_powerstate.c:263-276,395-412`) only filters userspace `miscfifo` events, not hardware
  IRQ wake, and `STREAMING_SUSPENDING` (the event that latches it) is not emitted when `streaming_client_count == 0`
  (`syncboss_spi_core.c:2114-2119`). Still start with the proximity sensor **uncovered** (`PROX_OFF`) so state is
  unambiguous: verify tracking/prox active before sleeping -> uncover -> sleep -> cover to wake.
- Last-resort hardware recovery: holding power ~10 s triggers PMIC hardware reset regardless of kernel state. RAM-only
  `fastboot boot` does not change active slot or `misc`, so after any reset the headset boots its previously flashed
  `boot_a` normally. `/var/lib/q2` flags on userdata persist across reboots until deleted - delete flags to return to
  default sleep refusal.

Also note: if the headset stays tethered to a PC over USB-C during deep sleep, USB host traffic can cause an immediate
USB wakeup. Test untethered on battery (logs go to `/var/log/q2/sleep.txt` and `/var/log/q2/sleep-dmesg.txt` and survive
reboot), or use serial to watch live `dmesg` knowing USB may wake the device. Do not boot deep tests with `q2_test=1`.

**Do not trust "no hang" alone as proof of SoC suspend.** On 5cbc `lpm_suspend_enter` (`lpm-levels.c:1728-1766`) always
returns `0` even when `psci_enter_sleep` fails (or prints `Failed suspend` and returns `0` when `idx < 0`). Verify a real
suspend from: `/sys/power/suspend_stats/success` (and `fail`/`last_failed_dev`/`last_failed_step`) deltas, wall-clock
vs monotonic jump across `systemd-sleep`, and kernel PM lines in `/var/log/q2/sleep-dmesg.txt` (`PM: suspend entry` ->
`PM: suspend exit`, absence of `Failed suspend` / `suspend_noirq` `-EBUSY` aborts).

## Island `fwloader` prox calibration fix

`/vendor/firmware/PROX_PS_*` are symlinks to `/persist/PROX_PS_*`. Outside the Android chroot those absolute symlink
targets do not resolve on the host root, so island's `fwloader` previously answered `-1` to `PROX_PS_*` firmware requests,
and kernel `prox_cal_read_attempted` cached `prox_canc = thdl = thdh = -1` permanently for that boot
(`syncboss_powerstate.c:104-107,529-531`). Adding `$R/persist/$n` to `fwloader`'s candidate paths lets first open load the
real calibration from the read-only persist mount.

## Rollback to default

```
sudo rm -f /var/lib/q2/sleepstandby /var/lib/q2/allowsuspend /var/lib/q2/sleepprox /var/lib/q2/sleepbt_off /var/lib/q2/sleepnomute /var/lib/q2/sleepmode /var/lib/q2/sleeptimeout
sudo rm -f /run/q2sleep/ignore /run/q2sleep/wake /run/systemd/sleep.conf.d/zz-q2sleep.conf
sudo rm -f /etc/systemd/system/systemd-suspend.service.d/q2-sleep.conf
sudo /usr/bin/q2kms on
sudo reboot
```

Also delete `/var/lib/q2/nobt` only if you created it just for these tests and want Bluetooth back on the next boot. If you
manually added unit drop-ins or unmasked targets in `/run` (tmpfs), a reboot clears them automatically.

`init` rewrites `sleep.conf.d`, the `systemd-suspend.service.d` drop-in and `/usr/bin/q2sleep` from its heredocs on every
boot, so removing the flags in `/var/lib/q2` and rebooting restores the exact default sleep-refusal configuration.
