---
title: Windows Update Failure
platform: windows
category: windows_update
subcategory: update
topic: installation failure
os_versions:
  - Windows 10
  - Windows 11
device_types:
  - laptop
  - desktop
symptoms:
  - Windows Update failed
  - update will not install
severity: medium
---
# Problem

Windows Update cannot download or install an update.

# Symptoms

Settings may show a failed update, an error code, or repeated retries.

# Possible Causes

Low disk space, interrupted internet access, or an update-specific issue can prevent installation.

# Diagnostic Indicators

Use `diagnostic_id: storage_information` when storage is suspected. Use `diagnostic_id: network_connectivity` when downloads cannot start.

# Diagnostic Steps

Ask for the visible update error message and whether the device has enough space.

# Recommended Fixes

`manual_action`: retry through Windows Update after connectivity and storage are verified. Do not disable security protections or run unreviewed scripts.

# Verification

Confirm that Windows Update reports the installation as complete.

# Escalation

Escalate for repeated update error codes after basic evidence is collected.
