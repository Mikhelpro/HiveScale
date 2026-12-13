/// HiveScale API client. The session stays in memory and ends with the app.
library;

import 'dart:convert';
import 'dart:math';

import 'package:http/http.dart' as http;

class ApiException implements Exception {
  const ApiException(this.message, [this.status = 0]);
  final String message;
  final int status;
  @override
  String toString() => message;
}

class Api {
  Api(this.base, {http.Client? client}) : _http = client ?? http.Client();
  final Uri base;
  final http.Client _http;
  String? _cookie;
  String? _csrf;
  Map<String, dynamic>? me;

  Future<dynamic> _send(String method, String path, [Object? body]) async {
    final r = http.Request(method, base.resolve('/api$path'))
      ..headers.addAll({
        'Accept': 'application/json',
        if (body != null) 'Content-Type': 'application/json',
        if (_cookie != null) 'Cookie': _cookie!,
        if (_csrf != null) 'X-CSRF-Token': _csrf!,
      });
    if (body != null) r.body = jsonEncode(body);
    http.Response res;
    try {
      res = await http.Response.fromStream(await _http.send(r).timeout(const Duration(seconds: 15)));
    } catch (_) {
      throw const ApiException('HiveScale cannot be reached. Check the internet connection.');
    }
    final set = res.headers['set-cookie'];
    final session = set == null ? null : RegExp(r'hs_session=[^;]*').stringMatch(set);
    if (session != null) _cookie = session;
    final data = res.body.isEmpty ? null : jsonDecode(utf8.decode(res.bodyBytes));
    if (res.statusCode >= 400) {
      final d = data is Map ? data['detail'] : null;
      throw ApiException(d is Map ? '${d['message']}' : d is String ? d : 'The request was not accepted.', res.statusCode);
    }
    return data;
  }

  Future<dynamic> get(String path) => _send('GET', path);
  Future<dynamic> post(String path, [Object? body]) => _send('POST', path, body ?? const {});

  Future<void> signIn(String email, String password) async {
    final mode = await get('/auth/mode') as Map;
    if (mode['mode'] != 'local') {
      throw const ApiException('This server uses a sign-in provider. The app cannot use it yet, so continue in the web dashboard.');
    }
    await post('/auth/login', {'email': email, 'password': password});
    me = (await get('/me') as Map).cast<String, dynamic>();
    _csrf = me!['csrf'] as String;
  }

  /// Polls a claim or command until it settles. A lost connection while waiting is not a failure of the command.
  Future<Map<String, dynamic>> settle(String path, {Duration every = const Duration(seconds: 1), Duration limit = const Duration(minutes: 4)}) async {
    final end = DateTime.now().add(limit);
    while (DateTime.now().isBefore(end)) {
      try {
        final row = (await get(path) as Map).cast<String, dynamic>();
        if (row['state'] != 'pending' && row['state'] != 'sent') return row;
      } on ApiException catch (e) {
        if (e.status != 0) rethrow;
      }
      await Future<void>.delayed(every);
    }
    return {'state': 'unconfirmed', 'reason': 'no_acknowledgement'};
  }
}

String uuid4([Random? random]) {
  final r = random ?? Random.secure();
  final b = List<int>.generate(16, (_) => r.nextInt(256));
  b[6] = b[6] & 15 | 64;
  b[8] = b[8] & 63 | 128;
  final h = b.map((x) => x.toRadixString(16).padLeft(2, '0')).join();
  return '${h.substring(0, 8)}-${h.substring(8, 12)}-${h.substring(12, 16)}-${h.substring(16, 20)}-${h.substring(20)}';
}

String kg(Object? grams, [int digits = 2]) => grams is num ? '${(grams / 1000).toStringAsFixed(digits)} kg' : 'unknown';

const _reasons = {
  'pairing_closed': 'Pairing is closed. Press the setup button on the scale and try again.',
  'proof_mismatch': 'The scale could not prove its identity.',
  'already_registered': 'This scale already belongs to an organization.',
  'hive_already_has_a_scale': 'This hive already has a scale.',
  'not_delivered': 'The scale is not online yet. Check its Wi-Fi and try again.',
  'no_acknowledgement': 'The scale did not answer.',
  'support_missing': 'Not all four supports are reporting.',
  'unstable': 'The weight kept moving. Shelter the hive from wind and try again.',
  'mass_changed': 'The weight changed after the measurement. Measure again.',
  'preview_expired': 'The measurement expired. Measure again.',
  'calibration_changed': 'The calibration changed. Measure again.',
  'tare_changed': 'Another empty weight was saved meanwhile. Measure again.',
  'busy': 'The scale is already measuring.',
};
String reasonText(Object? reason) => _reasons[reason] ?? 'The scale refused this (${reason ?? 'no reason given'}).';
