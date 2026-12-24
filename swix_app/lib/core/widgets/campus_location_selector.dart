import 'package:dio/dio.dart';
import 'package:flutter/material.dart';

import '../api/api_client.dart';
import '../services/token_storage.dart';

class CampusLocationSelector extends StatefulWidget {
  const CampusLocationSelector({
    required this.locationId,
    required this.locationDetails,
    required this.onLocationChanged,
    required this.onDetailsChanged,
    super.key,
  });

  final int? locationId;
  final String locationDetails;
  final ValueChanged<int?> onLocationChanged;
  final ValueChanged<String> onDetailsChanged;

  @override
  State<CampusLocationSelector> createState() =>
      _CampusLocationSelectorState();
}

class _CampusLocationSelectorState extends State<CampusLocationSelector> {
  late Future<List<_CampusLocation>> _locations;

  @override
  void initState() {
    super.initState();
    _locations = _loadLocations();
  }

  Future<List<_CampusLocation>> _loadLocations() async {
    final token = await const TokenStorage().getToken();
    if (token == null || token.isEmpty) {
      throw Exception('Please log in again to load campus locations.');
    }
    final response = await Dio().get(
      '${ApiClient.baseUrl}/campus-locations/',
      options: Options(headers: {'Authorization': 'Token $token'}),
    );
    final data = response.data;
    final items = data is Map
        ? data['results'] as List? ?? const []
        : data as List;
    return items
        .map(
          (item) => _CampusLocation.fromJson(
            Map<String, dynamic>.from(item as Map),
          ),
        )
        .toList();
  }

  void _retry() {
    setState(() => _locations = _loadLocations());
  }

  _CampusLocation? _findLocation(
    List<_CampusLocation> locations,
    int? id,
  ) {
    for (final location in locations) {
      if (location.id == id) return location;
    }
    return null;
  }

  @override
  Widget build(BuildContext context) {
    return FutureBuilder<List<_CampusLocation>>(
      future: _locations,
      builder: (context, snapshot) {
        if (snapshot.connectionState != ConnectionState.done) {
          return InputDecorator(
            decoration: const InputDecoration(
              labelText: 'Campus location',
              border: OutlineInputBorder(),
            ),
            child: const Row(
              children: [
                SizedBox(
                  width: 18,
                  height: 18,
                  child: CircularProgressIndicator(strokeWidth: 2),
                ),
                SizedBox(width: 12),
                Text('Loading locations for your school...'),
              ],
            ),
          );
        }
        if (snapshot.hasError) {
          return InputDecorator(
            decoration: const InputDecoration(
              labelText: 'Campus location',
              border: OutlineInputBorder(),
            ),
            child: Row(
              mainAxisAlignment: MainAxisAlignment.spaceBetween,
              children: [
                const Expanded(child: Text('Could not load campus locations.')),
                TextButton(onPressed: _retry, child: const Text('Retry')),
              ],
            ),
          );
        }

        final locations = snapshot.data ?? const [];
        if (locations.isEmpty) {
          return InputDecorator(
            decoration: const InputDecoration(
              labelText: 'Campus location',
              border: OutlineInputBorder(),
            ),
            child: const Text(
              'No campus locations have been added for your school yet. '
              'You can continue without one for now.',
            ),
          );
        }

        final selectedLocation = _findLocation(locations, widget.locationId);

        return Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            DropdownButtonFormField<int>(
              initialValue: selectedLocation?.id,
              isExpanded: true,
              decoration: const InputDecoration(
                labelText: 'Campus location',
                helperText: 'Only locations for your selected school are shown.',
                border: OutlineInputBorder(),
              ),
              items: locations
                  .map(
                    (location) => DropdownMenuItem<int>(
                      value: location.id,
                      child: Text(location.name),
                    ),
                  )
                  .toList(),
              onChanged: (value) {
                widget.onLocationChanged(value);
                final location = _findLocation(locations, value);
                if (location?.isOther != true) {
                  widget.onDetailsChanged('');
                }
              },
              validator: (value) =>
                  value == null ? 'Choose a campus location.' : null,
            ),
            if (selectedLocation?.isOther == true) ...[
              const SizedBox(height: 16),
              TextFormField(
                key: ValueKey('other-location-${widget.locationId}'),
                initialValue: widget.locationDetails,
                maxLength: 255,
                textCapitalization: TextCapitalization.sentences,
                decoration: const InputDecoration(
                  labelText: 'Specify the location on campus',
                  hintText: 'e.g. beside the main library',
                  border: OutlineInputBorder(),
                ),
                onChanged: widget.onDetailsChanged,
                validator: (value) => value == null || value.trim().isEmpty
                    ? 'Specify where the business is located on campus.'
                    : null,
              ),
            ],
          ],
        );
      },
    );
  }
}

class _CampusLocation {
  const _CampusLocation({
    required this.id,
    required this.name,
    required this.isOther,
  });

  final int id;
  final String name;
  final bool isOther;

  factory _CampusLocation.fromJson(Map<String, dynamic> json) =>
      _CampusLocation(
        id: json['id'] is int
            ? json['id'] as int
            : int.parse(json['id'].toString()),
        name: json['name']?.toString() ?? '',
        isOther: json['is_other'] == true,
      );
}
