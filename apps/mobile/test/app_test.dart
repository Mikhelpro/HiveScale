// Runs with a pretend scale and a pretend server. It proves the app's flow, not Bluetooth or a real board.
import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:hivescale_mobile/api.dart';
import 'package:hivescale_mobile/main.dart';
import 'package:hivescale_mobile/provisioning.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';

class Server {
  final requests = <http.Request>[];
  String claimState = 'completed', confirmState = 'applied';
  String? claimReason;
  Map<String, dynamic>? colony;

  Api api() => Api(Uri.parse('http://test'), client: MockClient(handle));

  Future<http.Response> handle(http.Request r) async {
    requests.add(r);
    final p = r.url.path;
    Object reply(Object o) => o;
    final body = switch (p) {
      '/api/auth/mode' => reply({'mode': 'local'}),
      '/api/auth/login' => reply({'ok': true}),
      '/api/me' => reply({'csrf': 'token-1', 'organizations': [{'id': 'o1', 'role': 'technician'}]}),
      '/api/orgs/o1/overview' => reply({'hives': [
          {'id': 'h1', 'name': 'T-01', 'apiary_name': 'Upper', 'state': 'no_scale'},
          {'id': 'h2', 'name': 'T-02', 'apiary_name': 'Upper', 'state': 'ok', 'device': {'id': 'HS-0002'}}]}),
      '/api/devices/HS-0021/claim' => reply({'id': 'c1', 'state': 'pending'}),
      '/api/claims/c1' => reply({'id': 'c1', 'state': claimState, 'reason': claimReason}),
      '/api/hives/h1' => reply({'id': 'h1', 'name': 'T-01', 'device': {'id': 'HS-0021'}, 'installation': {'id': 'i1'}, 'colony': colony}),
      '/api/devices/HS-0021/tare-preview' => reply({'id': 'p1', 'state': 'pending'}),
      '/api/commands/p1' => reply({'id': 'p1', 'state': 'applied', 'result': {'preview_token': 'tok', 'mass_g': 18110, 'calibration_version': 3, 'tare_version': 0}}),
      '/api/devices/HS-0021/tare-confirm' => reply({'id': 'x', 'state': 'pending'}),
      _ when p.startsWith('/api/commands/') => reply({'state': confirmState, 'reason': 'mass_changed', 'result': {'mass_g': 18110, 'tare_version': 1}}),
      _ => null,
    };
    if (body == null) return http.Response('{"detail":"Not found"}', 404);
    return http.Response(jsonEncode(body), 200, headers: p.endsWith('login') ? {'set-cookie': 'hs_session=s1; HttpOnly; Path=/'} : {});
  }
}

Future<void> signIn(WidgetTester t, Server s, ProvisioningTransport transport) async {
  await t.pumpWidget(HiveScaleApp(api: s.api(), transport: transport));
  await t.enterText(find.byType(TextField).at(0), 'tech@example.org');
  await t.enterText(find.byType(TextField).at(1), 'secret-password');
  await t.tap(find.text('Sign in'));
  await t.pumpAndSettle();
}

Future<void> openSetup(WidgetTester t) async {
  await t.tap(find.text('Set up a scale'));
  await t.pumpAndSettle();
  await t.enterText(find.byType(TextField).at(0), 'HIVESCALE:1:HS-0021');
  await t.enterText(find.byType(TextField).at(1), 'ABCD-EFGH-JKMN-PQRS');
}

Future<void> press(WidgetTester t, String label) async {
  await t.tap(find.text(label));
  await t.pumpAndSettle();
}

Future<void> chooseHive(WidgetTester t) async {
  await t.tap(find.byType(DropdownButtonFormField<String>));
  await t.pumpAndSettle();
  await t.tap(find.text('T-01 · Upper').last);
  await t.pumpAndSettle();
}

void main() {
  test('labels', () {
    expect(parseLabel('HIVESCALE:1:HS-0021'), 'HS-0021');
    expect(parseLabel(' hs-0021 '), 'HS-0021');
    expect(parseLabel('HIVESCALE:2:HS-0021'), null);
    expect(parseLabel('https://example.org'), null);
    expect(uuid4(), matches(RegExp(r'^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$')));
  });

  testWidgets('setup recovers from each failure, registers, then saves the empty weight', (t) async {
    final s = Server();
    final ble = MockTransport(delay: Duration.zero, failures: [SetupError.permission, SetupError.wrongCode]);
    await signIn(t, s, ble);
    await openSetup(t);
    expect(find.textContaining('Simulated Bluetooth'), findsOneWidget);
    await press(t, 'Connect');
    expect(find.text(SetupError.permission.message), findsOneWidget);
    await press(t, 'Connect');
    expect(find.text(SetupError.wrongCode.message), findsOneWidget);
    await press(t, 'Connect');

    await t.enterText(find.byType(TextField).last, 'short'); // refused by the access point
    await press(t, 'Connect the scale');
    expect(find.text(SetupError.wifiPassword.message), findsOneWidget);
    await t.enterText(find.byType(TextField).last, 'wifi-secret-123');
    await press(t, 'Connect the scale');
    expect(ble.joined, 'Demo farm');
    expect(ble.connected, false);

    await chooseHive(t);
    await press(t, 'Register scale');
    expect(find.text('HS-0021 is linked to the hive.'), findsOneWidget);
    await press(t, 'Measure the empty hive');
    await press(t, 'Measure empty hive');
    expect(find.text('18.11 kg'), findsOneWidget);
    await press(t, 'Save as empty weight');
    expect(find.text('Saved on the scale.'), findsOneWidget);

    // The Wi-Fi password never reaches the server, and changes carry the session and CSRF token.
    expect(s.requests.where((r) => r.body.contains('wifi-secret') || '${r.url}'.contains('wifi-secret')), isEmpty);
    final claim = s.requests.firstWhere((r) => r.url.path.endsWith('/claim'));
    expect(claim.headers['Cookie'], 'hs_session=s1');
    expect(claim.headers['X-CSRF-Token'], 'token-1');
  });

  testWidgets('a lost Bluetooth connection returns to the first step', (t) async {
    final ble = MockTransport(delay: Duration.zero);
    await signIn(t, Server(), ble);
    await openSetup(t);
    await press(t, 'Connect');
    ble.failures.add(SetupError.disconnected);
    await t.enterText(find.byType(TextField).last, 'wifi-secret-123');
    await press(t, 'Connect the scale');
    expect(find.text(SetupError.disconnected.message), findsOneWidget);
    expect(find.text('Connect'), findsOneWidget);
  });

  testWidgets('a refused claim explains itself and can be repeated', (t) async {
    final s = Server()
      ..claimState = 'failed'
      ..claimReason = 'pairing_closed';
    await signIn(t, s, const UnavailableTransport());
    await openSetup(t);
    await press(t, 'Connect');
    expect(find.text(SetupError.unavailable.message), findsOneWidget);
    await press(t, 'The scale is already on Wi-Fi');
    await chooseHive(t);
    await press(t, 'Register scale');
    expect(find.textContaining('Pairing is closed'), findsOneWidget);
    s.claimState = 'completed';
    await press(t, 'Register scale');
    expect(find.text('HS-0021 is linked to the hive.'), findsOneWidget);
  });

  testWidgets('an unknown tare result is not reported as saved or repeated', (t) async {
    final s = Server()..confirmState = 'unconfirmed';
    final api = s.api();
    await t.pumpWidget(MaterialApp(home: TarePage(api: api, hiveId: 'h1')));
    await t.pumpAndSettle();
    await press(t, 'Measure empty hive');
    await press(t, 'Save as empty weight');
    expect(find.textContaining('not known whether'), findsOneWidget);
    await press(t, 'Save as empty weight');
    final ids = s.requests.where((r) => r.url.path.endsWith('tare-confirm')).map((r) => jsonDecode(r.body)['command_id']).toSet();
    expect(ids.length, 1);
  });

  testWidgets('an occupied hive offers no tare', (t) async {
    final s = Server()..colony = {'label': 'A'};
    await t.pumpWidget(MaterialApp(home: TarePage(api: s.api(), hiveId: 'h1')));
    await t.pumpAndSettle();
    expect(find.text('Measure empty hive'), findsNothing);
    expect(find.textContaining('change since installation'), findsOneWidget);
  });
}
