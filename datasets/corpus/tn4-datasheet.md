# TN-4 Temperature and Humidity Sensor: Datasheet

The TN-4 is a wireless sensor for laboratories, cold stores and clean rooms. It replaces the TN-3, which is no longer sold.

## Measurements

| Property | Range | Accuracy |
|---|---|---|
| Temperature | -40 °C to 85 °C | ±0.2 °C between 0 °C and 60 °C, otherwise ±0.5 °C |
| Relative humidity | 0 % to 100 % | ±2 % between 20 % and 80 %, otherwise ±3.5 % |

The TN-4 takes one reading per minute by default. The interval can be set between 10 seconds and 60 minutes.

## Power

The sensor uses two AA lithium batteries. At the default interval of one minute they last about 30 months. At an interval of 10 seconds they last about 5 months. Rechargeable batteries are not supported, because their voltage is too low.

Below 15 percent charge the sensor sends a low-battery warning. Below 5 percent it stops transmitting but continues to record.

## Connectivity

The TN-4 communicates with a Ferrowick gateway over an 868 MHz radio link. The range is about 90 metres indoors and 600 metres in the open. One gateway supports up to 120 sensors.

If the connection is lost, the sensor stores up to 50,000 readings in its internal memory and sends them when the connection returns. When the memory is full, the oldest readings are overwritten.

## Error codes

| Code | Meaning | What to do |
|---|---|---|
| E-1017 | Humidity element is wet | Dry the sensor for 24 hours at room temperature |
| E-1042 | Calibration has expired | Order a recalibration, or replace the sensor head |
| E-1043 | Calibration data is damaged | Replace the sensor head; recalibration is not possible |
| E-2003 | No gateway found | Move the sensor closer, or check the gateway's power |
| E-2008 | Gateway rejected the sensor | Register the sensor again in the cloud portal |

## Calibration

Each sensor is calibrated before delivery. The calibration is valid for 24 months. A recalibration costs 85 euros and takes about 10 working days. A custom calibration at up to five temperature points is available for 140 euros.

## Environment

The housing is rated IP65, which means it is protected against dust and water jets, but it must not be submerged. The sensor weighs 118 grams including batteries.
