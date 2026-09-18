---
title: Windows Wi-Fi Connected but No Internet
platform: windows
category: networking
subcategory: wifi
topic: connectivity
os_versions:
  - Windows 10
  - Windows 11
device_types:
  - laptop
  - desktop
symptoms:
  - connected to Wi-Fi but websites do not load
  - connected no internet
severity: medium
---
# Problem

Windows shows that Wi-Fi is connected, but browsers and other apps cannot access the internet.

# Symptoms

The Wi-Fi icon may show Connected, No Internet. Other devices may or may not work on the same router.

# Possible Causes

The router may lack internet access, DNS resolution may be failing, or the laptop may have a local network issue.

# Diagnostic Indicators

Use `diagnostic_id: network_status` to confirm an active Wi-Fi interface. Use `diagnostic_id: network_connectivity` to check the predefined internet target.

# Diagnostic Steps

Collect one diagnostic at a time and compare its result with the user's observation.

# Recommended Fixes

When DNS-related evidence is sufficient, request the controlled `fix_id: flush_dns_cache` with explicit user confirmation. Otherwise use `manual_action`: ask the user to check whether another device can open a website on the same Wi-Fi.

# Verification

After a controlled fix, verify that a website loads and that the fix executor verification succeeds.

# Escalation

Escalate when the router has no internet connection or the evidence is inconclusive.
