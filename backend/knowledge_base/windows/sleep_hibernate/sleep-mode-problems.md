---
title: Sleep Mode Problems on Windows
platform: windows
category: sleep
subcategory: sleep_mode
topic: sleep and wake
os_versions:
  - Windows 10
  - Windows 11
device_types:
  - laptop
  - desktop
symptoms:
  - laptop will not stay asleep
  - computer wakes up unexpectedly
  - sleep mode is unstable
severity: medium
---

# Problem

The laptop or desktop may not stay asleep, may wake on its own, or may not resume normally from sleep.

# Symptoms

- The PC wakes unexpectedly while idle
- Sleep mode drains battery or does not reduce power use
- The screen turns on but the system does not fully resume
- The machine does not respond after the user closes the lid or presses Sleep

# Possible Causes

- A device such as a USB hub, mouse, keyboard, or network adapter is waking the PC
- Windows Update or background services are preventing sleep
- A driver or firmware issue is interfering with power states
- A power plan or lid-close behavior is configured incorrectly
- A program is preventing the computer from entering a low-power state

# Safe Diagnostic Steps

1. Open Command Prompt as Administrator and run `powercfg /a` to see which sleep states are available.
2. Open Settings > System > Power & battery and review the screen and sleep settings.
3. In Command Prompt, run `powercfg /lastwake` to see what last woke the device.
4. Run `powercfg /waketimers` to find scheduled tasks or wake timers.
5. Check Device Manager for devices that are allowed to wake the computer.

# Step-by-Step Fix

1. In Device Manager, right-click the device and open Properties.
2. On the Power Management tab, clear the option to allow the device to wake the computer when not needed.
3. Disable unnecessary wake timers in the Power Options advanced settings.
4. Update chipset, graphics, network, and battery drivers from the manufacturer support page.
5. Adjust the power plan so sleep behaves as expected when the lid closes or the display turns off.
6. Restart after driver or power-plan changes and test sleep again.

# Verification

- The system stays asleep when it should.
- The system resumes normally when the user opens the lid or presses a key.
- Battery drain is reduced during overnight sleep.

# When to Escalate

- The PC wakes repeatedly even after disabling wake devices and timers
- Sleep works only intermittently after a driver or BIOS update
- The laptop shuts down, freezes, or refuses to resume from sleep

# Safety Notes

- Do not modify BIOS or firmware settings unless the manufacturer instructions explicitly support it.
- If the device wakes on network events, restrict wake on LAN to a trusted office environment.
- If the laptop battery or charging behavior is also unstable, treat that as a separate power issue.
