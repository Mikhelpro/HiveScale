import 'package:flutter/material.dart';

import 'api.dart';
import 'provisioning.dart';

/// flutter run --dart-define=API=http://10.0.2.2:8000 --dart-define=MOCK_BLE=true
const _apiBase = String.fromEnvironment('API', defaultValue: 'http://10.0.2.2:8000');
const _mockBle = bool.fromEnvironment('MOCK_BLE');

void main() => runApp(HiveScaleApp(api: Api(Uri.parse(_apiBase)), transport: _mockBle ? MockTransport() : const UnavailableTransport()));

class HiveScaleApp extends StatelessWidget {
  const HiveScaleApp({super.key, required this.api, required this.transport});
  final Api api;
  final ProvisioningTransport transport;

  @override
  Widget build(BuildContext context) {
    const green = Color(0xFF154C3E), ink = Color(0xFF173B32);
    const rounded = RoundedRectangleBorder(borderRadius: BorderRadius.all(Radius.circular(10)));
    return MaterialApp(
      title: 'HiveScale',
      debugShowCheckedModeBanner: false,
      theme: ThemeData(
        colorScheme: ColorScheme.fromSeed(seedColor: green, primary: green, secondary: const Color(0xFFFFC043), surface: Colors.white, onSurface: ink),
        scaffoldBackgroundColor: const Color(0xFFF5F6F1),
        filledButtonTheme: FilledButtonThemeData(style: FilledButton.styleFrom(minimumSize: const Size(0, 48), shape: rounded)),
        outlinedButtonTheme: OutlinedButtonThemeData(style: OutlinedButton.styleFrom(minimumSize: const Size(0, 48), shape: rounded)),
        inputDecorationTheme: const InputDecorationTheme(border: OutlineInputBorder(), filled: true, fillColor: Colors.white),
      ),
      home: SignInPage(api: api, transport: transport),
    );
  }
}

/// One scrolling column, an optional error line and a simulated-Bluetooth notice.
class Sheet extends StatelessWidget {
  const Sheet({super.key, required this.title, required this.children, this.error, this.busy = false, this.simulated = false});
  final String title;
  final List<Widget> children;
  final String? error;
  final bool busy, simulated;

  @override
  Widget build(BuildContext context) => Scaffold(
        appBar: AppBar(title: Text(title), backgroundColor: Colors.white),
        body: SafeArea(
          child: ListView(padding: const EdgeInsets.all(20), children: [
            if (simulated)
              Container(
                padding: const EdgeInsets.all(12),
                margin: const EdgeInsets.only(bottom: 16),
                color: const Color(0xFFFFF0DF),
                child: const Text('Simulated Bluetooth. No real scale is being set up.', style: TextStyle(fontWeight: FontWeight.bold)),
              ),
            for (final c in children) Padding(padding: const EdgeInsets.only(bottom: 14), child: c),
            if (busy) const LinearProgressIndicator(),
            if (error != null) Semantics(liveRegion: true, child: Text(error!, style: const TextStyle(color: Color(0xFF8A1C1C), fontSize: 16))),
          ]),
        ),
      );
}

/// Runs an action with a busy flag and shows its failure in plain words.
mixin Busy<T extends StatefulWidget> on State<T> {
  bool busy = false;
  String? error;

  Future<void> run(Future<void> Function() action) async {
    if (busy) return;
    setState(() {
      busy = true;
      error = null;
    });
    String? failed;
    try {
      await action();
    } on ApiException catch (e) {
      failed = e.message;
    } on SetupException catch (e) {
      failed = e.error.message;
    }
    if (mounted) {
      setState(() {
        busy = false;
        error = failed;
      });
    }
  }
}

class SignInPage extends StatefulWidget {
  const SignInPage({super.key, required this.api, required this.transport});
  final Api api;
  final ProvisioningTransport transport;
  @override
  State<SignInPage> createState() => _SignInPageState();
}

class _SignInPageState extends State<SignInPage> with Busy {
  final email = TextEditingController(), password = TextEditingController();

  @override
  Widget build(BuildContext context) => Sheet(title: 'HiveScale', error: error, busy: busy, children: [
        const Text('Sign in to set up a scale.'),
        TextField(controller: email, decoration: const InputDecoration(labelText: 'Email'), keyboardType: TextInputType.emailAddress, autocorrect: false),
        TextField(controller: password, decoration: const InputDecoration(labelText: 'Password'), obscureText: true),
        FilledButton(
          onPressed: busy
              ? null
              : () => run(() async {
                    await widget.api.signIn(email.text.trim(), password.text);
                    password.clear();
                    if (context.mounted) {
                      await Navigator.pushReplacement(context, MaterialPageRoute<void>(builder: (_) => HivesPage(api: widget.api, transport: widget.transport)));
                    }
                  }),
          child: const Text('Sign in'),
        ),
      ]);
}

class HivesPage extends StatefulWidget {
  const HivesPage({super.key, required this.api, required this.transport});
  final Api api;
  final ProvisioningTransport transport;
  @override
  State<HivesPage> createState() => _HivesPageState();
}

class _HivesPageState extends State<HivesPage> with Busy {
  List<Map<String, dynamic>> hives = [];

  @override
  void initState() {
    super.initState();
    load();
  }

  Future<void> load() => run(() async {
        final found = <Map<String, dynamic>>[];
        for (final org in widget.api.me!['organizations'] as List) {
          if (!const ['owner', 'technician'].contains(org['role'])) continue;
          final data = await widget.api.get('/orgs/${org['id']}/overview') as Map;
          found.addAll((data['hives'] as List).map((h) => (h as Map).cast<String, dynamic>()));
        }
        hives = found;
      });

  Future<void> open(Widget page) async {
    await Navigator.push(context, MaterialPageRoute<void>(builder: (_) => page));
    await load();
  }

  @override
  Widget build(BuildContext context) => Sheet(title: 'Hives', error: error, busy: busy, children: [
        if (!busy && error == null && hives.isEmpty) const Text('No hive that you may set up. Owners and technicians can register scales.'),
        FilledButton(
          onPressed: hives.any((h) => h['state'] == 'no_scale')
              ? () => open(SetupPage(api: widget.api, transport: widget.transport, hives: hives.where((h) => h['state'] == 'no_scale').toList()))
              : null,
          child: const Text('Set up a scale'),
        ),
        if (hives.isNotEmpty && !hives.any((h) => h['state'] == 'no_scale')) const Text('Every hive has a scale. Add a hive in the web dashboard first.'),
        for (final h in hives.where((h) => h['state'] != 'no_scale'))
          Card(
            color: Colors.white,
            child: ListTile(
              title: Text('${h['name']} · ${h['apiary_name']}'),
              subtitle: Text('${h['device']?['id'] ?? ''}${h['state'] == 'ok' ? '' : ' · needs attention'}'),
              trailing: const Text('Empty weight'),
              onTap: () => open(TarePage(api: widget.api, hiveId: h['id'] as String)),
            ),
          ),
      ]);
}

/// Label, Bluetooth, Wi-Fi, then the server-side proof of possession.
class SetupPage extends StatefulWidget {
  const SetupPage({super.key, required this.api, required this.transport, required this.hives, this.pollEvery = const Duration(seconds: 1)});
  final Api api;
  final ProvisioningTransport transport;
  final List<Map<String, dynamic>> hives;
  final Duration pollEvery;
  @override
  State<SetupPage> createState() => _SetupPageState();
}

enum _Step { label, wifi, hive, done }

class _SetupPageState extends State<SetupPage> with Busy {
  final label = TextEditingController(), code = TextEditingController(), wifiPassword = TextEditingController();
  _Step step = _Step.label;
  List<Network> networks = [];
  String? ssid, hiveId;
  bool occupied = false;

  String get deviceId => parseLabel(label.text) ?? '';

  @override
  void dispose() {
    widget.transport.close();
    super.dispose();
  }

  Future<void> connect() async {
    if (deviceId.isEmpty) throw const ApiException('The scale ID looks like HS-0007.');
    await widget.transport.connect(deviceId, code.text);
    networks = await widget.transport.networks();
    ssid = networks.isEmpty ? null : networks.first.ssid;
    step = _Step.wifi;
  }

  Future<void> join() async {
    try {
      await widget.transport.join(ssid!, wifiPassword.text);
    } on SetupException catch (e) {
      if (e.error == SetupError.disconnected) step = _Step.label;
      rethrow;
    } finally {
      wifiPassword.clear(); // never kept, never sent to the cloud
    }
    await widget.transport.close();
    step = _Step.hive;
  }

  Future<void> claim() async {
    final row = await widget.api.post('/devices/$deviceId/claim', {'setup_code': code.text, 'hive_id': hiveId, 'change_only': occupied}) as Map;
    final end = await widget.api.settle('/claims/${row['id']}', every: widget.pollEvery);
    if (end['state'] != 'completed') throw ApiException(reasonText(end['reason']));
    code.clear();
    step = _Step.done;
  }

  @override
  Widget build(BuildContext context) => Sheet(
        title: 'Set up a scale',
        error: error,
        busy: busy,
        simulated: widget.transport.simulated,
        children: switch (step) {
          _Step.label => [
              const Text('1 of 3 · Press the setup button on the scale. Pairing stays open for ten minutes.'),
              TextField(controller: label, decoration: const InputDecoration(labelText: 'Scale ID or label text', hintText: 'HS-0007'), textCapitalization: TextCapitalization.characters, autocorrect: false),
              TextField(controller: code, decoration: const InputDecoration(labelText: 'Setup code from the protected label'), autocorrect: false, enableSuggestions: false),
              FilledButton(onPressed: busy ? null : () => run(connect), child: const Text('Connect')),
              OutlinedButton(
                onPressed: busy ? null : () => run(() async => deviceId.isEmpty ? throw const ApiException('The scale ID looks like HS-0007.') : step = _Step.hive),
                child: const Text('The scale is already on Wi-Fi'),
              ),
            ],
          _Step.wifi => [
              const Text('2 of 3 · Choose the Wi-Fi for this scale. The password goes from this phone to the scale only.'),
              DropdownButtonFormField<String>(
                value: ssid,
                decoration: const InputDecoration(labelText: 'Wi-Fi, 2.4 GHz'),
                items: [for (final n in networks) DropdownMenuItem(value: n.ssid, child: Text('${n.ssid} (${n.rssi} dBm)'))],
                onChanged: (v) => setState(() => ssid = v),
              ),
              TextField(controller: wifiPassword, decoration: const InputDecoration(labelText: 'Wi-Fi password'), obscureText: true, autocorrect: false, enableSuggestions: false),
              FilledButton(onPressed: busy || ssid == null ? null : () => run(join), child: const Text('Connect the scale')),
            ],
          _Step.hive => [
              Text('3 of 3 · Link $deviceId to a hive. The scale must prove its identity, so keep it powered and close by.'),
              DropdownButtonFormField<String>(
                value: hiveId,
                decoration: const InputDecoration(labelText: 'Hive'),
                items: [for (final h in widget.hives) DropdownMenuItem(value: h['id'] as String, child: Text('${h['name']} · ${h['apiary_name']}'))],
                onChanged: (v) => setState(() => hiveId = v),
              ),
              CheckboxListTile(value: occupied, onChanged: (v) => setState(() => occupied = v!), contentPadding: EdgeInsets.zero, title: const Text('Bees already live in this hive')),
              if (occupied) const Text('The scale will show the change since installation. The empty weight stays unknown.'),
              FilledButton(onPressed: busy || hiveId == null ? null : () => run(claim), child: const Text('Register scale')),
            ],
          _Step.done => [
              Text('$deviceId is linked to the hive.', style: Theme.of(context).textTheme.titleLarge),
              Text(occupied ? 'It shows the change since now.' : 'Next, measure the empty hive.'),
              if (!occupied)
                FilledButton(
                  onPressed: () => Navigator.pushReplacement(context, MaterialPageRoute<void>(builder: (_) => TarePage(api: widget.api, hiveId: hiveId!))),
                  child: const Text('Measure the empty hive'),
                ),
              OutlinedButton(onPressed: () => Navigator.pop(context), child: const Text('Done')),
            ],
        },
      );
}

/// Two stages, like the web dashboard: the scale measures, then applies only what was confirmed.
class TarePage extends StatefulWidget {
  const TarePage({super.key, required this.api, required this.hiveId, this.pollEvery = const Duration(seconds: 1)});
  final Api api;
  final String hiveId;
  final Duration pollEvery;
  @override
  State<TarePage> createState() => _TarePageState();
}

class _TarePageState extends State<TarePage> with Busy {
  Map<String, dynamic>? hive, preview, saved;
  String confirmId = uuid4();
  final equipment = TextEditingController(text: 'Bottom board, Brood box, Frames, Lid');

  @override
  void initState() {
    super.initState();
    run(() async => hive = (await widget.api.get('/hives/${widget.hiveId}') as Map).cast<String, dynamic>());
  }

  String get device => '/devices/${hive!['device']['id']}';
  Object? get installation => (hive!['installation'] as Map)['id'];

  Future<void> measure() async {
    preview = null;
    final row = await widget.api.post('$device/tare-preview', {'installation_id': installation}) as Map;
    final end = await widget.api.settle('/commands/${row['id']}', every: widget.pollEvery);
    if (end['state'] != 'applied') throw ApiException(reasonText(end['reason']));
    confirmId = uuid4();
    preview = end;
  }

  Future<void> confirm() async {
    final r = preview!['result'] as Map;
    // The same id is sent again after a lost connection, so the scale saves at most once.
    await widget.api.post('$device/tare-confirm', {
      'command_id': confirmId,
      'preview_command_id': preview!['id'],
      'preview_token': r['preview_token'],
      'installation_id': installation,
      'calibration_version': r['calibration_version'],
      'expected_tare_version': r['tare_version'],
      'equipment': equipment.text.split(','),
    });
    final end = await widget.api.settle('/commands/$confirmId', every: widget.pollEvery);
    if (end['state'] == 'unconfirmed') {
      throw const ApiException('It is not known whether the weight was saved. Check the hive page later and do not repeat it yet.');
    }
    preview = null;
    if (end['state'] != 'applied') throw ApiException(reasonText(end['reason']));
    saved = end;
  }

  @override
  Widget build(BuildContext context) {
    final big = Theme.of(context).textTheme.displaySmall;
    return Sheet(
      title: hive == null ? 'Empty weight' : 'Empty weight of ${hive!['name']}',
      error: error,
      busy: busy,
      children: hive == null
          ? []
          : saved != null
              ? [
                  const Text('Saved on the scale.'),
                  Text(kg((saved!['result'] as Map)['mass_g']), style: big),
                  OutlinedButton(onPressed: () => Navigator.pop(context), child: const Text('Done')),
                ]
              : hive!['colony'] != null
                  ? const [Text('A colony is recorded in this hive, so its empty weight cannot be measured now. HiveScale shows the change since installation instead.')]
                  : preview != null
                      ? [
                          Text(kg((preview!['result'] as Map)['mass_g']), style: big),
                          Text('On the scale: ${equipment.text}'),
                          const Text('Keep everything as it is. The scale checks the weight again before saving.'),
                          FilledButton(onPressed: busy ? null : () => run(confirm), child: const Text('Save as empty weight')),
                          OutlinedButton(onPressed: busy ? null : () => run(measure), child: const Text('Measure again')),
                        ]
                      : [
                          const Text('Place the whole empty hive on the scale, with everything that will stay on it. Nothing may lean on the ground or a wall.'),
                          TextField(controller: equipment, decoration: const InputDecoration(labelText: 'Equipment on the scale, separated by commas')),
                          FilledButton(onPressed: busy ? null : () => run(measure), child: const Text('Measure empty hive')),
                          if (busy) const Text('Measuring for 60 seconds. Do not touch the hive.'),
                        ],
    );
  }
}
