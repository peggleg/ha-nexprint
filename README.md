# Nexprint for Home Assistant
[![hacs_badge](https://img.shields.io/badge/HACS-Custom-orange.svg)](https://github.com/hacs/integration)
<a href="https://buymeacoffee.com/peggleg"><img src="https://cdn.buymeacoffee.com/buttons/v2/default-yellow.png" alt="Buy Me A Coffee" height="20"></a>

A custom Home Assistant integration for [Nexprint](https://www.nexprint.com/) (Elegoo's 3D model platform), designed for installation via HACS / Home Assistant Marketplace.

## Features

- **Account Authentication**:
  - **Email & Password**: Uses Elegoo's hybrid AES-128-CBC + RSA-PKCS1v15 authentication flow with automatic OAuth token refresh.
  - Set password under `Profile` > `Settings`
  - **Terms Acceptance**: Enforces explicit acceptance of the Nexprint Terms of Use and Privacy Policy during setup.
- **Account Authentication using Google Session Token**:
  - Open your browser and log in to Nexprint using your Google account (or email).
  - Open Developer Tools (Press F12 or right-click anywhere and select Inspect).
  - Click on the Network tab at the top of the DevTools panel.
  - In the Network filter search box (top left of the Network tab), type: /token
  - Refresh the page
  - Look for a request named token (the URL path will end in /gateway/api/v1/account-center-server/token).
  - Click on that request, then select the Response tab on the right side.
  - Look at the JSON output. You will see your tokens right there (`access_token` & `refresh_token`)
  - **Terms Acceptance**: Enforces explicit acceptance of the Nexprint Terms of Use and Privacy Policy during setup.

In the Network filter search box (top left of the Network tab), type:
  - **Terms Acceptance**: Enforces explicit acceptance of the Nexprint Terms of Use and Privacy Policy during setup.
- **Profile, Creator & Points Sensors**:
  - `Profile` (`sensor.nexprint_<user>_profile`): Nickname, User ID, email, country, configured printers, and avatar URL.
  - `Creator points` (`sensor.nexprint_<user>_creator_points`): Total points, with available, frozen, unlock time, and expiring-this-month attributes.
  - `Available points` (`sensor.nexprint_<user>_available_points`): Points ready to spend.
  - `Frozen points` (`sensor.nexprint_<user>_frozen_points`): Points still locked, with `frozen_unlocks_at` (last unlock), `next_unlock_at`, and `unlock_schedule` attributes. `unlock_schedule` maps each UTC date from today through the next 7 days to the points unlocking that day.
  - `Chests available` (`sensor.nexprint_<user>_chests_available`): Number of unopened chests (`statuses=AVAILABLE`).
  - `Available for withdrawal` (`sensor.nexprint_<user>_available_for_withdrawal`): Cash available to withdraw in USD, with total earned, withdrawn, pending withdrawal, and withdrawal count as attributes.
  - `Vouchers available` (`sensor.nexprint_<user>_vouchers_available`): Number of unused Bonus Boost vouchers, with each voucher's name, multiplier, cash cap, and expiry as attributes.
  - `Best voucher boost` (`sensor.nexprint_<user>_best_voucher_boost`): Highest multiplier among available vouchers (`0` when none), with the best voucher's details as attributes.
  - `Models in review` (`sensor.nexprint_<user>_models_in_review`): Models currently in the review pipeline, with model details as attributes.
  - `Failed models` (`sensor.nexprint_<user>_models_failed`): Models that failed review, with the cleaned rejection reason and model URL as attributes.
  - `Published models` (`sensor.nexprint_<user>_published_models`): Total published models (`userPublishedModelCount`).
  - `Followers` (`sensor.nexprint_<user>_followers`): Total followers (`userFollowerCount`) and following count.
  - `Total likes` (`sensor.nexprint_<user>_total_likes`): Total likes (`userGetStarPeopleCount`) and favorites (`userGetFavoritePeopleCount`).
  - `Total downloads` (`sensor.nexprint_<user>_total_downloads`): Total model downloads (`userGetDownloadCount`) and prints (`userGetPrintCount`).
  - `Unread messages` (`sensor.nexprint_<user>_unread_messages`): Total unread notifications with category breakdown (`system`, `comments`, `following`, `activity`, `models`).

### Model review event

The integration fires `nexprint_model_review_changed` when a model leaves review, fails review, or is resubmitted. The event data includes `change` (`approved`, `rejected`, `resubmitted`, or `changed`), the affected `approved` / `rejected` / `resubmitted` model lists, and the current `in_review`, `failed`, and `published` counts.

```yaml
automation:
  - alias: Nexprint model review changed
    trigger:
      - platform: event
        event_type: nexprint_model_review_changed
    action:
      - service: persistent_notification.create
        data:
          title: "Nexprint: {{ trigger.event.data.change }}"
          message: >-
            {% set models = trigger.event.data.rejected
               + trigger.event.data.approved
               + trigger.event.data.resubmitted %}
            {{ models | map(attribute='name') | join(', ') }}
```

## Installation (HACS / Home Assistant Marketplace)

1. Open **HACS / Marketplace** in Home Assistant.
2. Click the three-dots menu in the top right and select **Custom repositories**.
3. Add the GitHub repository [Nexprint](https://github.com/peggleg/ha-nexprint) with category **Integration**, then install **Nexprint**.
4. Restart Home Assistant.
5. Go to **Settings -> Devices & Services -> Add Integration**, search for **Nexprint**, and sign in.