# TN-4 Firmware Release Notes

Updates are installed through the cloud portal. An update takes about four minutes per sensor, and the sensor does not record during that time.

## Version 3.4.1 (2 June 2026)

- Fixed: sensors could report E-2003 for up to ten minutes after a gateway restart, although the gateway was working.
- Fixed: the low-battery warning was sent twice.

## Version 3.4.0 (11 May 2026)

- New: the reading interval can be changed without restarting the sensor.
- Changed: the internal memory holds 50,000 readings instead of 20,000.
- Known problem: E-2003 may appear after a gateway restart. Fixed in 3.4.1.

## Version 3.3.2 (9 February 2026)

- Security: closed a vulnerability in the radio pairing process, tracked as FW-SA-2026-03. An attacker within radio range could register a sensor with a foreign gateway. All customers should update.

Sensors with a version older than 3.3.2 are no longer supported since 1 May 2026.

## Version 3.3.0 (17 November 2025)

- New: humidity readings are corrected for temperature, which improves accuracy above 60 °C.
- Changed: the default reading interval is one minute. It was five minutes before.
- Removed: support for the TN-2 gateway.

## Version 3.2.0 (4 August 2025)

- New: error code E-1043 distinguishes damaged calibration data from an expired calibration (E-1042).
- Fixed: the clock drifted by up to two minutes per month.

## Downgrading

Downgrading to an earlier version is not possible after installing 3.3.2 or later, because the new pairing process is not compatible with older versions.
