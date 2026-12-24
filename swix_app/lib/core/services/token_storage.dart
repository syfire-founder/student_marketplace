import 'package:flutter_secure_storage/flutter_secure_storage.dart';

class TokenStorage {
  static const String _tokenKey = 'auth_token';
  static const String _adminKey = 'auth_is_admin';
  static const String _roleKey = 'auth_admin_role';

  final FlutterSecureStorage _storage;

  const TokenStorage({this._storage = const FlutterSecureStorage()});

  Future<void> saveToken(
    String token, {
    bool isAdmin = false,
    String? role,
  }) async {
    await _storage.write(key: _tokenKey, value: token);
    await _storage.write(key: _adminKey, value: isAdmin ? 'true' : 'false');

    if (isAdmin && role != null && role.isNotEmpty) {
      await _storage.write(key: _roleKey, value: role);
    } else {
      await _storage.delete(key: _roleKey);
    }

    final verify = await _storage.read(key: _tokenKey);

    if (verify == null || verify.isEmpty) {
      throw Exception('Token was not persisted to secure storage.');
    }
  }

  Future<String?> getToken() async {
    return _storage.read(key: _tokenKey);
  }

  Future<bool> getIsAdmin() async {
    return await _storage.read(key: _adminKey) == 'true';
  }

  Future<String?> getAdminRole() async {
    return _storage.read(key: _roleKey);
  }

  Future<void> deleteToken() async {
    await _storage.delete(key: _tokenKey);
    await _storage.delete(key: _adminKey);
    await _storage.delete(key: _roleKey);
  }
}
