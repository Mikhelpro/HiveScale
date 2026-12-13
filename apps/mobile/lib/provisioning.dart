/// Wi-Fi setup of a scale over Bluetooth. Wi-Fi passwords go from this phone to the scale and nowhere else.
library;

enum SetupError {
  notFound('No scale found. Press the setup button on the scale and stay within two metres.'),
  permission('Bluetooth is off or not allowed for this app. Allow it in the phone settings.'),
  wrongCode('The setup code does not match this scale. Check the separate protected label.'),
  wifiPassword('The scale could not join: the Wi-Fi password was refused. Try again.'),
  wifiNotFound('The scale cannot see this Wi-Fi. It needs a 2.4 GHz network in range.'),
  disconnected('The Bluetooth connection was lost. Move closer and try again.'),
  unavailable('This build has no Bluetooth support yet. Use Espressif\'s "ESP BLE Provisioning" app for this step.');

  const SetupError(this.message);
  final String message;
}

class SetupException implements Exception {
  const SetupException(this.error);
  final SetupError error;
}

class Network {
  const Network(this.ssid, this.rssi);
  final String ssid;
  final int rssi;
}

/// The real implementation must speak Espressif unified provisioning over BLE, security 1, with the setup code as
/// proof of possession and the device id as the advertised name. See docs/MOBILE.md.
abstract class ProvisioningTransport {
  bool get simulated;
  Future<void> connect(String deviceId, String setupCode);
  Future<List<Network>> networks();

  /// Completes when the scale reports that it joined. Never log the password.
  Future<void> join(String ssid, String password);
  Future<void> close();
}

class UnavailableTransport implements ProvisioningTransport {
  const UnavailableTransport();
  @override
  bool get simulated => false;
  @override
  Future<void> connect(String deviceId, String setupCode) => throw const SetupException(SetupError.unavailable);
  @override
  Future<List<Network>> networks() => throw const SetupException(SetupError.unavailable);
  @override
  Future<void> join(String ssid, String password) => throw const SetupException(SetupError.unavailable);
  @override
  Future<void> close() async {}
}

/// A pretend scale for development. It proves nothing about Bluetooth, radio range or a real board.
class MockTransport implements ProvisioningTransport {
  MockTransport({this.delay = const Duration(milliseconds: 600), List<SetupError>? failures}) : failures = failures ?? [];
  final Duration delay;

  /// Thrown one per step, in order, before the step succeeds.
  final List<SetupError> failures;
  String? joined;
  bool connected = false;

  Future<void> _step() async {
    await Future<void>.delayed(delay);
    if (failures.isNotEmpty) {
      final e = failures.removeAt(0);
      if (e == SetupError.disconnected) connected = false;
      throw SetupException(e);
    }
  }

  @override
  bool get simulated => true;

  @override
  Future<void> connect(String deviceId, String setupCode) async {
    await _step();
    connected = true;
  }

  @override
  Future<List<Network>> networks() async {
    if (!connected) throw const SetupException(SetupError.disconnected);
    await _step();
    return const [Network('Demo farm', -52), Network('Demo office', -71)];
  }

  @override
  Future<void> join(String ssid, String password) async {
    if (!connected) throw const SetupException(SetupError.disconnected);
    await _step();
    if (password.length < 8) throw const SetupException(SetupError.wifiPassword);
    joined = ssid;
  }

  @override
  Future<void> close() async => connected = false;
}

/// Reads a label like `HIVESCALE:1:HS-0007`, or an id typed by hand. Null when it is neither.
String? parseLabel(String text) {
  final t = text.trim().toUpperCase();
  return RegExp(r'^(?:HIVESCALE:1:)?(HS-[0-9A-Z]{4,16})$').firstMatch(t)?.group(1);
}
