---
title: Ethernet Not Working on Windows
platform: windows
category: networking
subcategory: ethernet
topic: wired network connection
os_versions:
  - Windows 10
  - Windows 11
device_types:
  - laptop
  - desktop
symptoms:
  - ethernet connection is not active
  - no internet over wired connection
  - ethernet cable lights are off
severity: medium
---

# Problem

A wired Ethernet connection is not connecting to the network or internet even though the cable and port appear to be present.

## Common Symptoms

- The network icon shows a cable or no connection
- A browser cannot load pages over Ethernet
- The connection speed stays at no connection, limited, or unavailable
- The Ethernet adapter may show disconnected in Network Connections

## Possible Causes

- Faulty cable or damaged port
- Disabled adapter or misconfigured network driver
- Network switch or router issue
- IP configuration problem
- Bad driver or outdated network adapter software

## Safe Diagnostic Steps

1. Check whether the Ethernet cable is firmly connected on both ends.
2. Look at the port LEDs on the laptop or docking station.
3. Open Network Connections and confirm the Ethernet adapter is enabled.
4. Open Command Prompt and run: `ipconfig`.
5. Check whether the adapter has an IP address or whether it shows a media disconnected state.

## Step-by-Step Fix

1. Restart the modem or router if other devices are also failing.
2. Try a different Ethernet cable and a different network port.
3. In Settings > Network & Internet > Advanced network settings, check that the Ethernet adapter is enabled.
4. Right-click the Ethernet adapter in Device Manager and select Update driver.
5. If the adapter still fails, disable and re-enable it, then renew the IP configuration using `ipconfig /renew`.

## Verification

- The adapter should show an active connection and an IP address.
- A website should load over the wired connection.
- Speed and connection status should show normal activity.

## When to Escalate

- The port or cable is physically damaged
- The adapter disappears from Device Manager or shows repeated faults
- There is no link light even after testing the cable and port

## Safety Notes

- Do not force the cable into a misaligned port.
- If the laptop has a damaged Ethernet jack, stop using it and seek repair.
- Use a compatible Ethernet adapter or docking station if the internal port is faulty.
