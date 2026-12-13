# Mobile app

This native app is not needed today: the dashboard can be put on the phone's home screen ([DEPLOYMENT.md](DEPLOYMENT.md)).

```powershell
cd apps/mobile
flutter test
flutter run --dart-define=API=http://10.0.2.2:8000 --dart-define=MOCK_BLE=true
```

`MOCK_BLE=true` uses a pretend scale and says so on every setup step. Without it the Bluetooth step reports that it is
not available and the rest of the app works.

Done: sign-in with local accounts, setup in three steps with recovery from each failure, claim, two-stage tare. The Wi-Fi
password is cleared after each attempt and never goes to the server.

Missing:

1. A real `ProvisioningTransport`: Espressif unified provisioning over BLE, security 1, proof of possession = setup code
   without dashes, device name = scale id. Until then Espressif's free "ESP BLE Provisioning" app should do the same step.
2. Camera scan of the QR label. The text can be typed.
3. Sign-in through the OIDC provider, once it is chosen. Session storage between starts.
4. Any test on a phone, and the store packaging. `flutter run` itself was not tried: no phone or emulator was used.
