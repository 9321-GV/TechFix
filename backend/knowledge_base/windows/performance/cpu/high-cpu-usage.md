---
title: High CPU Usage on Windows
platform: windows
category: performance
subcategory: cpu
topic: processor utilization
os_versions:
  - Windows 10
  - Windows 11
device_types:
  - laptop
  - desktop
symptoms:
  - high CPU usage
  - fan is loud
severity: medium
---
# Problem

The laptop is slow and processor use may be high.

# Symptoms

The fan runs loudly, applications lag, or the laptop becomes warm.

# Possible Causes

A demanding application, update activity, or background workload may be using processor time.

# Diagnostic Indicators

Use `diagnostic_id: cpu_information` to collect current processor utilization and logical processor count.

# Diagnostic Steps

Ask whether the slowdown is constant or occurs only with one application.

# Recommended Fixes

`manual_action`: close a clearly identified unnecessary application after saving work.

# Verification

Check whether utilization and responsiveness improve.

# Escalation

Escalate if high utilization persists without a user-visible workload.
