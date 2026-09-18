---
title: Hibernate or Resume Problems on Windows
platform: windows
category: sleep
subcategory: hibernate
topic: resume and hibernate
os_versions:
  - Windows 10
  - Windows 11
device_types:
  - laptop
  - desktop
symptoms:
  - hibernate is not working
  - computer won't resume from hibernate
  - hibernate mode is stuck
severity: medium
---

# Problem

The system may fail to enter hibernate or may not resume correctly after the machine has been suspended to disk.

# Symptoms

- The PC stays on instead of hibernating
- A hibernated machine appears to turn on but then reboots or stalls
- Data is not restored correctly after resume
- The system reports a problem restoring the previous session

# Possible Causes

- Insufficient free disk space for the hibernate file
- Driver or firmware incompatibility during resume
- An external device or startup application is preventing the system from settling into low-power state
- Fast Startup or modern standby settings are interacting poorly with debug or restore processes
- Corruption in the system state or power configuration

# Safe Diagnostic Steps

1. Open Command Prompt as Administrator and run `powercfg /a` to confirm whether hibernate is supported.
2. Check whether the system has enough free disk space for a hibernate file.
3. In an elevated Command Prompt, run `powercfg /h on` to re-enable hibernation if it is disabled.
4. Review Disk Cleanup or Storage settings to free space if the hiberfil.sys file is being pressured.
5. Test with a clean startup to rule out startup applications interfering with resume.

# Step-by-Step Fix

1. Re-enable hibernation using `powercfg /h on` if the feature is missing.
2. Free space on the system drive before testing hibernation again.
3. Update chipset, graphics, storage, and power-management drivers from the device maker support page.
4. Disable Fast Startup temporarily to separate hibernate behavior from hybrid shutdown issues.
5. Remove unnecessary startup apps and restart before testing resume again.
6. If the device still fails, reset the power plan to the default recommended plan.

# Verification

- The system can enter hibernate normally.
- Resume brings the previous session back without restart loops or freezing.
- Nothing critical is lost after the device wakes.

# When to Escalate

- The machine cannot hibernate or resume after clean power-plan resets
- The system crashes or blue-screens during wake or resume
- The issue occurs on multiple Windows updates or on different power states

# Safety Notes

- Do not delete hibernation files unless the system is stable and safe to reboot.
- If the issue appears after hardware or BIOS changes, check support documentation before adjusting power settings.
- If the device also reports overheating, battery problems, or driver warnings, handle those issues first.
