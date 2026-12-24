import 'package:dio/dio.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import 'auth_provider.dart';

enum AuthStatus { initial, loading, authenticated, unauthenticated, error }

class AuthState {
  final AuthStatus status;
  final String? errorMessage;
  final String? adminRole;

  const AuthState({required this.status, this.errorMessage, this.adminRole});

  const AuthState.initial()
    : status = AuthStatus.initial,
      errorMessage = null,
      adminRole = null;

  AuthState copyWith({
    AuthStatus? status,
    String? errorMessage,
    String? adminRole,
    bool clearAdminRole = false,
  }) {
    return AuthState(
      status: status ?? this.status,
      errorMessage: errorMessage,
      adminRole: clearAdminRole ? null : adminRole ?? this.adminRole,
    );
  }
}

class AuthController extends Notifier<AuthState> {
  @override
  AuthState build() => const AuthState.initial();

  Future<void> checkAuthentication() async {
    state = state.copyWith(status: AuthStatus.loading, errorMessage: null);

    final repository = ref.read(authRepositoryProvider);

    try {
      final token = await repository.getStoredToken();

      if (token == null || token.isEmpty) {
        state = const AuthState(status: AuthStatus.unauthenticated);
        return;
      }

      final session = await repository.getSession();

      state = AuthState(
        status: AuthStatus.authenticated,
        adminRole: session['role'] as String?,
      );
    } on DioException catch (e) {
      final statusCode = e.response?.statusCode;

      if (statusCode == 401) {
        try {
          await repository.logout();
          state = const AuthState(status: AuthStatus.unauthenticated);
        } catch (_) {
          state = AuthState(
            status: AuthStatus.error,
            errorMessage:
                'Your session expired, but local credentials could not be cleared. Please retry.',
          );
        }
      } else if (statusCode == 403) {
        state = AuthState(
          status: AuthStatus.error,
          errorMessage:
              'Your session could not be verified because access was denied.',
        );
      } else {
        state = AuthState(
          status: AuthStatus.error,
          errorMessage: 'Unable to verify your session. Check your connection.',
        );
      }
    } catch (e) {
      state = AuthState(
        status: AuthStatus.error,
        errorMessage: e.toString().replaceFirst('Exception: ', ''),
      );
    }
  }

  Future<void> login({
    required String username,
    required String password,
  }) async {
    state = state.copyWith(
      status: AuthStatus.loading,
      errorMessage: null,
      clearAdminRole: true,
    );

    try {
      final repository = ref.read(authRepositoryProvider);

      final result = await repository.login(
        username: username,
        password: password,
      );

      state = AuthState(
        status: AuthStatus.authenticated,
        adminRole: result['role'] as String?,
      );
    } catch (e) {
      state = AuthState(
        status: AuthStatus.error,
        errorMessage: e.toString().replaceFirst('Exception: ', ''),
      );
    }
  }

  Future<void> register({
    required String username,
    required String email,
    required String password,
  }) async {
    state = state.copyWith(
      status: AuthStatus.loading,
      errorMessage: null,
      clearAdminRole: true,
    );

    try {
      final repository = ref.read(authRepositoryProvider);
      final complete = await repository.register(
        username: username,
        email: email,
        password: password,
      );

      state = AuthState(
        status: complete
            ? AuthStatus.authenticated
            : AuthStatus.unauthenticated,
      );
    } catch (e) {
      state = AuthState(
        status: AuthStatus.error,
        errorMessage: e.toString().replaceFirst('Exception: ', ''),
      );
    }
  }

  Future<void> verifyRegistration({
    required String email,
    required String code,
  }) async {
    state = state.copyWith(
      status: AuthStatus.loading,
      errorMessage: null,
      clearAdminRole: true,
    );

    try {
      final repository = ref.read(authRepositoryProvider);
      await repository.verifyRegistration(email: email, code: code);

      state = const AuthState(status: AuthStatus.authenticated);
    } catch (e) {
      state = AuthState(
        status: AuthStatus.error,
        errorMessage: e.toString().replaceFirst('Exception: ', ''),
      );
    }
  }

  Future<void> logout() async {
    try {
      final repository = ref.read(authRepositoryProvider);
      await repository.logout();

      state = const AuthState(status: AuthStatus.unauthenticated);
    } catch (e) {
      state = AuthState(
        status: AuthStatus.error,
        errorMessage: e.toString().replaceFirst('Exception: ', ''),
      );
    }
  }
}

final authControllerProvider = NotifierProvider<AuthController, AuthState>(
  AuthController.new,
);
