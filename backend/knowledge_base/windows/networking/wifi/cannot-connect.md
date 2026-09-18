---
title: Windows Wi-Fi Cannot Connect
platform: windows
category: networking
subcategory: wifi
topic: connection
os_versions:
  - Windows 10
  - Windows 11
device_types:
  - laptop
symptoms:
  - Wi-Fi network cannot connect
  - wireless network unavailable
severity: medium
---
# Problem

A Windows laptop cannot connect to or join the intended Wi-Fi network.

# Symptoms

The network is unavailable, asks repeatedly for credentials, or immediately disconnects.

# Possible Causes

Airplane mode, disabled Wi-Fi, incorrect network credentials, weak signal, or a router-side access issue can cause this.

# Diagnostic Indicators

Use `diagnostic_id: network_status` to identify whether a Wi-Fi interface is available and active.

# Diagnostic Steps

Ask whether airplane mode is off and whether the intended network is visible. Do not request passwords.

# Recommended Fixes

`manual_action`: reconnect through Windows Wi-Fi settings using credentials known to the user. No current controlled fix changes saved Wi-Fi credentials.

# Verification

Confirm that Windows reports Connected and then check internet access separately.

# Escalation

Escalate for repeated authentication failures or organization-managed networks.
