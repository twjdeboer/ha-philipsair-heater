# Philips Air+ Heater (cloud) for Home Assistant

A Home Assistant custom integration for Philips Air+ **heaters**. It connects
through the **Philips Air+ cloud**, the same way the Philips Air+ app does, so
Home Assistant and the heater do **not** need to be on the same network.

Philips runs two Air+ clouds. Newer devices use the Versuni cloud; "v3"
devices such as the CX5120 use the older MxChip/AWS IoT cloud. The integration
looks for your devices in both and uses whichever one has your heater.

Supported today: **Philips CX5120** (5000 series 2-in-1 heater/fan). Other Air+
heaters can be added with one entry in
[`models.py`](custom_components/philips_air_heater/models.py) (see
[Adding a heater model](#adding-a-heater-model)).

> **Status: early / unverified.** The cloud protocol and the CX5120 data fields
> come from community reverse-engineering (see [Credits](#credits)). This
> integration has automated tests but has **not yet been confirmed against a
> real CX5120 over the cloud**. If something doesn't work, turn on debug logging
> and attach the integration's **diagnostics download** to an issue.

## Design

The integration only **exposes the heater** as standard Home Assistant
entities. It contains **no control logic**: no humidity thresholds and no
sensor choices. Control logic belongs in Home Assistant itself:

| Layer | Where | What |
|---|---|---|
| Device | this integration | `climate` entity, **Heating** switch, sensors |
| Humidity control | HA's built-in **Generic Hygrostat** helper | turns the Heating switch on/off from any humidity sensor |
| Extra rules (optional) | the [blueprint](#option-b-blueprint-with-temperature-cap-and-quiet-hours) in this repo | temperature cap, quiet hours |

So the integration works for anyone with a supported heater, and the humidity
logic works with any heater and any sensor.

## Entities

| Entity | Description |
|---|---|
| `climate.<name>` | Off / Heat / Auto / Fan only, presets `auto`, `high`, `low`, `ventilation`, target temperature (1–37 °C), room temperature, oscillation (swing) |
| `switch.<name>_heating` | **On** = heater on in a heating mode, **Off** = heater off. Use this for automations and hygrostats. The heating mode it uses is set in the integration options (default: Auto). |
| `sensor.<name>_temperature` | Room temperature measured by the heater |
| `sensor.<name>_heating_level` | off / idle / fan / low / medium / strong |
| `sensor.<name>_error_code` | Device error code (diagnostic) |
| `switch.<name>_beep`, `switch.<name>_child_lock` | Device settings (shown only if the heater reports them) |

## Installation

### HACS (recommended)

1. In Home Assistant open **HACS** → ⋮ (top right) → **Custom repositories**.
2. Repository: `https://github.com/twjdeboer/ha-philipsair-heater`, Type: **Integration** → **Add**.
3. Search HACS for **Philips Air+ Heater (cloud)** → **Download**.
4. Restart Home Assistant.

HACS shows new versions as updates, so there's no need to copy files by hand.

[![Open in HACS](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=twjdeboer&repository=ha-philipsair-heater&category=integration)

### Manual

Copy `custom_components/philips_air_heater` into your Home Assistant
`config/custom_components/` folder and restart.

## Setup

Your heater must already be added to your account in the **Philips Air+ app**.

1. Settings → Devices & services → **Add integration** → *Philips Air+ Heater (cloud)*.
2. Enter the email address of your Philips account. Philips emails you a one-time code.
3. Enter the code and choose the heater.

No password is stored. Home Assistant keeps a refresh token. If Philips ever
revokes it, Home Assistant asks you to log in again with a new code.

The Philips Air+ app keeps working alongside Home Assistant: the integration
uses its own MQTT client id, so the two don't disconnect each other.

## Keeping humidity below a target (for example 65%)

Heating a room lowers its **relative** humidity: warm air holds more water. It
doesn't remove moisture. Combine it with some ventilation if you can.

### Option A: Generic Hygrostat (recommended, no YAML)

1. In the integration's **Configure** dialog, pick the heating mode the
   *Heating* switch should use. **Auto** is a good choice: the heater then
   regulates to its own target temperature. Set that target (for example
   20–21 °C) on the climate entity, and it works as a safety cap so the room
   doesn't overheat.
2. Settings → Devices & services → Helpers → **Create helper** → **Generic hygrostat**:
   - *Humidifier switch*: `switch.<name>_heating`
   - *Humidity sensor*: your Zigbee humidity sensor
   - *Mode*: **Dehumidifier**
   - *Dry tolerance* / *Wet tolerance*: e.g. 2 % each
   - *Minimum cycle duration*: e.g. 10 minutes, to avoid rapid on/off
3. Set the new humidifier entity's target humidity to **65 %** and turn it on.

The hygrostat turns heating on above 67 % and off below 63 % (with 2 %
tolerances). You can turn the hygrostat off or change its target from a
dashboard.

Equivalent YAML:

```yaml
generic_hygrostat:
  - name: Bathroom humidity control
    humidifier: switch.living_room_heater_heating
    target_sensor: sensor.bathroom_humidity
    device_class: dehumidifier
    target_humidity: 65
    dry_tolerance: 2
    wet_tolerance: 2
    min_cycle_duration:
      minutes: 10
```

### Option B: blueprint with temperature cap and quiet hours

[![Import blueprint](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2Ftwjdeboer%2Fha-philipsair-heater%2Fblob%2Fmain%2Fblueprints%2Fautomation%2Fphilips_air_heater%2Fhumidity_heating.yaml)

[`blueprints/automation/philips_air_heater/humidity_heating.yaml`](blueprints/automation/philips_air_heater/humidity_heating.yaml)
adds:
- a maximum room temperature, taken from any temperature sensor,
- quiet hours with no heating.

It works with any humidity sensor and any heater switch.

## Adding a heater model

Everything model-specific is in
[`models.py`](custom_components/philips_air_heater/models.py): property ids,
presets, temperature scaling and heating levels. To add a heater, add a
`HeaterModel` entry to `MODELS` with the model number prefix (for example
`"CX3120"`).

Two good sources for the property mapping:
- [kongo09/philips-airpurifier-coap](https://github.com/kongo09/philips-airpurifier-coap):
  the device exposes the same properties locally as through the cloud.
- The **diagnostics download** of this integration, which lists every property
  your heater reports.

Pull requests are welcome.

## Troubleshooting

Enable debug logging:

```yaml
logger:
  logs:
    custom_components.philips_air_heater: debug
```

- **Entities unavailable**: the heater hasn't reported anything for 10 minutes,
  or the cloud connection is down. Check that the heater is online in the
  Philips Air+ app.
- **Values look wrong / missing**: download diagnostics (device page → ⋮ →
  *Download diagnostics*) and compare the raw `properties` with `models.py`.

### Local alternative

If you can let Home Assistant reach the heater's network (for example a
firewall rule from the HA host to the heater on UDP port 5683), the local
[philips-airpurifier-coap](https://github.com/kongo09/philips-airpurifier-coap)
integration also supports the CX5120 without the cloud. The same Generic
Hygrostat setup works with its entities.

## How it works

1. **Login:** Philips home.id (SAP CDC/Gigya) emails a one-time code. The
   session is exchanged for OAuth tokens of the Air+ app client.
2. **Device discovery** in both clouds:
   - **Versuni** (`prod.eu-da.iot.versuni.com`): device list and an MQTT
     signature, using the OAuth access token.
   - **MxChip** (`www.api.air.philips.com`): device list and pre-signed MQTT
     URLs. Requests are signed with your Philips account id.
3. **Control** over MQTT on WebSocket:
   - **Versuni:** `setPort` commands on the device's `Control` port via
     `da_ctrl/da-<device>/to_ncp`. The device reports on
     `da_ctrl/da-<device>/from_ncp`.
   - **MxChip:** AWS IoT device shadow. Writes go to `state.desired`, and the
     device answers in `state.reported`. The pre-signed URL expires after about
     an hour, so the integration reconnects every 50 minutes.

Only the EU region of the Versuni cloud is queried at the moment.

## Credits

- [ShorMeneses/philips-airplus-homeassistant](https://github.com/ShorMeneses/philips-airplus-homeassistant)
  (MIT): Air+ cloud login and the Versuni MQTT protocol. Its email login is adapted from
  [renaudallard/homeassistant_philips_homeid](https://github.com/renaudallard/homeassistant_philips_homeid).
- [kwesolowski/node-red-contrib-philips-airplus](https://github.com/kwesolowski/node-red-contrib-philips-airplus)
  (MIT): MxChip cloud API, request signing and device shadow control.
- [kongo09/philips-airpurifier-coap](https://github.com/kongo09/philips-airpurifier-coap):
  CX5120 property mapping.

## Disclaimer

Not affiliated with or endorsed by Philips or Versuni. The cloud API is
unofficial and may change at any time.

## Development

```bash
pip install -r requirements_test.txt
pytest
```
