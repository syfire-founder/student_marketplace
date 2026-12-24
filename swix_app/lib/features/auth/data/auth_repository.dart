import 'package:dio/dio.dart';

import '../../../core/api/api_client.dart';
import '../../../core/services/token_storage.dart';

class AuthRepository {
  final ApiClient apiClient;
  final TokenStorage tokenStorage;

  AuthRepository({required this.apiClient, required this.tokenStorage});

  Future<Map<String, dynamic>> login({
    required String username,
    required String password,
  }) async {
    try {
      final response = await apiClient.dio.post(
        '/auth/login/',
        data: {'username': username, 'password': password},
      );

      final data = Map<String, dynamic>.from(response.data as Map);
      final token = data['token']?.toString();

      if (token == null || token.isEmpty) {
        throw Exception('Login succeeded but no token was returned.');
      }

      final isAdmin = data['is_admin'] == true;
      final role = data['role']?.toString();

      if (isAdmin && role != 'super_admin' && role != 'school_admin') {
        throw Exception('The administrator account has an invalid role.');
      }

      await tokenStorage.saveToken(
        token,
        isAdmin: isAdmin,
        role: isAdmin ? role : null,
      );

      return {'is_admin': isAdmin, 'role': isAdmin ? role : null};
    } on DioException catch (e) {
      throw Exception(_extractError(e));
    }
  }

  Future<Map<String, dynamic>> getSession() async {
    final token = await tokenStorage.getToken();

    if (token == null || token.isEmpty) {
      throw Exception('No saved login session.');
    }

    final response = await apiClient.dio.get(
      '/auth/session/',
      options: Options(headers: {'Authorization': 'Token $token'}),
    );

    final data = Map<String, dynamic>.from(response.data as Map);
    final isAdmin = data['is_admin'] == true;
    final role = data['role']?.toString();

    if (isAdmin && role != 'super_admin' && role != 'school_admin') {
      throw Exception('The administrator account has an invalid role.');
    }

    await tokenStorage.saveToken(
      token,
      isAdmin: isAdmin,
      role: isAdmin ? role : null,
    );

    return {'is_admin': isAdmin, 'role': isAdmin ? role : null};
  }

  Future<bool> register({
    required String username,
    required String email,
    required String password,
  }) async {
    try {
      final response = await apiClient.dio.post(
        '/auth/register/',
        data: {'username': username, 'email': email, 'password': password},
      );

      final token = response.data['token']?.toString();

      if (token != null && token.isNotEmpty) {
        await tokenStorage.saveToken(token);
        return true;
      }

      return false;
    } on DioException catch (e) {
      throw Exception(_extractError(e));
    }
  }

  Future<String> verifyRegistration({
    required String email,
    required String code,
  }) async {
    try {
      final response = await apiClient.dio.post(
        '/auth/verify-registration/',
        data: {'email': email, 'code': code},
      );

      final token = response.data['token']?.toString();

      if (token == null || token.isEmpty) {
        throw Exception('Registration could not be completed.');
      }

      await tokenStorage.saveToken(token);
      return token;
    } on DioException catch (e) {
      throw Exception(_extractError(e));
    }
  }

  Future<void> logout() async {
    await tokenStorage.deleteToken();
  }

  Future<String?> getStoredToken() async {
    return tokenStorage.getToken();
  }

  String _extractError(DioException error) {
    final data = error.response?.data;

    if (data is Map) {
      if (data['detail'] != null) {
        return data['detail'].toString();
      }

      if (data.isNotEmpty) {
        return data.values.first.toString();
      }
    }

    return 'Something went wrong. Please try again.';
  }
}
