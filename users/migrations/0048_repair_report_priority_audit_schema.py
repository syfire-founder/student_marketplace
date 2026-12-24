from django.db import migrations


def repair_report_audit_schema(apps, schema_editor):
    Report = apps.get_model("users", "Report")
    connection = schema_editor.connection
    table_name = Report._meta.db_table

    field_names = [
        "priority_changed_at",
        "priority_changed_by",
    ]

    with connection.cursor() as cursor:
        existing_columns = {
            column.name
            for column in connection.introspection.get_table_description(
                cursor,
                table_name,
            )
        }

        existing_constraints = (
            connection.introspection.get_constraints(
                cursor,
                table_name,
            )
        )

    for field_name in field_names:
        field = Report._meta.get_field(field_name)

        if field.column not in existing_columns:
            schema_editor.add_field(Report, field)
            continue

        if field.is_relation:
            target_model = field.remote_field.model
            target_field = field.target_field

            expected_foreign_key = (
                target_model._meta.db_table,
                target_field.column,
            )

            matching_foreign_key = any(
                constraint.get("columns") == [field.column]
                and constraint.get("foreign_key") == expected_foreign_key
                for constraint in existing_constraints.values()
            )

            matching_index = any(
                constraint.get("columns") == [field.column]
                and constraint.get("index")
                for constraint in existing_constraints.values()
            )

            if not matching_foreign_key or not matching_index:
                raise RuntimeError(
                    f"Report field {field_name} exists, but its "
                    "foreign key or index is missing. Manual inspection "
                    "is required; refusing to modify a partial schema."
                )


class Migration(migrations.Migration):

    dependencies = [
        ("users", "0047_report_report_valid_target_and_more"),
    ]

    operations = [
        migrations.RunPython(
            repair_report_audit_schema,
            migrations.RunPython.noop,
        ),
    ]