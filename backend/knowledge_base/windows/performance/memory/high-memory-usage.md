---
title: High Memory Usage on Windows
platform: windows
category: performance
subcategory: memory
topic: memory utilization
os_versions:
  - Windows 10
  - Windows 11
device_types:
  - laptop
  - desktop
symptoms:
  - high memory usage
  - RAM usage is very high
  - applications freeze
severity: medium
---
# Problem

Windows becomes less responsive because available memory is low.

# Symptoms

Apps may pause, switch slowly, or display low-memory warnings.

# Possible Causes

Many open applications, browser tabs, or a memory-heavy application can reduce available RAM.

# Diagnostic Indicators

Use `diagnostic_id: memory_information` to collect total and available memory plus utilization.

# Diagnostic Steps

Ask which applications are open before suggesting changes.

# Recommended Fixes

`manual_action`: save work and close applications that are not needed. Do not force-close unknown processes.

# Verification

Confirm that available memory improves and the reported slowdown changes.

# Escalation

Escalate if memory remains near capacity after unnecessary applications are closed.
