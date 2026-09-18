---
title: Slow Windows Laptop
platform: windows
category: performance
subcategory: slow_pc
topic: responsiveness
os_versions:
  - Windows 10
  - Windows 11
device_types:
  - laptop
symptoms:
  - laptop is slow
  - applications take a long time to open
severity: medium
---
# Problem

A Windows laptop feels slow during normal use.

# Symptoms

Apps open slowly, switching windows lags, or the fan may run often.

# Possible Causes

High CPU use, limited available memory, insufficient disk space, startup load, or pending updates may contribute.

# Diagnostic Indicators

Use `diagnostic_id: cpu_information`, `diagnostic_id: memory_information`, and `diagnostic_id: storage_information` one at a time.

# Diagnostic Steps

Start with the smallest useful measurement based on the user's symptoms.

# Recommended Fixes

`manual_action`: close unnecessary applications or review startup applications. No current controlled fix automatically changes startup settings.

# Verification

Ask whether the laptop is more responsive after the identified cause is addressed.

# Escalation

Escalate for repeated freezing, unexpected restarts, or consistently high utilization without an identifiable app.
