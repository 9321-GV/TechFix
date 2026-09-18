---
title: Windows Laptop Won't Boot
platform: windows
category: boot
topic: startup failure
os_versions:
  - Windows 10
  - Windows 11
device_types:
  - laptop
symptoms:
  - laptop won't boot
  - stuck on logo or boot screen
  - black screen at startup
severity: high
---

# Problem

The laptop does not fully start Windows, stays stuck on the logo, or powers on but never reaches the login screen.

## Common Symptoms

- The laptop turns on but stops at the manufacturer logo
- The screen remains black with the power light on
- It loops back to startup or shows a spinning indicator
- It suddenly powers off or restarts repeatedly

## Possible Causes

- Corrupted startup files or Windows update issue
- Failing storage drive or bad sectors
- Faulty RAM or unstable hardware
- Power or battery problem during startup
- Driver or external device conflict

## Safe Diagnostic Steps

1. Disconnect USB devices, external drives, and docking stations.
2. Try a forced shutdown by holding the power button for 10-15 seconds.
3. Check whether the screen shows any error message or recovery screen.
4. If the laptop starts to Windows Recovery, select Troubleshoot > Startup Repair.
5. If it does not start at all, connect to AC power and retry before testing deeper hardware.

## Step-by-Step Fix

1. Power off the laptop completely.
2. Remove all external devices and restart.
3. If you reach the recovery environment, choose Startup Repair.
4. If startup repair fails, use Advanced options > Startup Settings and restart in Safe Mode if possible.
5. If Safe Mode works, run a Windows Update and check for driver issues.
6. If the laptop still fails to boot, test the drive health or have the storage checked by a technician.

## Verification

- Windows should reach the login screen or desktop.
- Startup should no longer hang on the logo or cycle repeatedly.
- Recovery options should stop appearing if the system is healthy.

## When to Escalate

- The laptop cycles continuously or shows repeated blue screens during startup
- You hear clicking or grinding from the drive
- The system boots only with external devices disconnected
- The storage or RAM may be failing

## Safety Notes

- Do not repeatedly force restarts if the storage is making abnormal noises.
- Back up data as soon as the machine starts working again.
- If the laptop has hardware damage or a failing SSD/HDD, professional diagnosis is safer than repeated restarts.
