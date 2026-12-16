from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0012_guia_indexes"),
    ]

    operations = [
        migrations.AddField(
            model_name="integrationconfig",
            name="ldap_enabled",
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name="integrationconfig",
            name="ldap_name",
            field=models.CharField(blank=True, max_length=255),
        ),
        migrations.AddField(
            model_name="integrationconfig",
            name="ldap_host",
            field=models.CharField(blank=True, max_length=255),
        ),
        migrations.AddField(
            model_name="integrationconfig",
            name="ldap_port",
            field=models.PositiveIntegerField(default=389),
        ),
        migrations.AddField(
            model_name="integrationconfig",
            name="ldap_base_dn",
            field=models.CharField(blank=True, max_length=512),
        ),
        migrations.AddField(
            model_name="integrationconfig",
            name="ldap_bind_dn",
            field=models.CharField(blank=True, max_length=512),
        ),
        migrations.AddField(
            model_name="integrationconfig",
            name="ldap_use_bind",
            field=models.BooleanField(default=True),
        ),
        migrations.AddField(
            model_name="integrationconfig",
            name="ldap_user_filter",
            field=models.CharField(
                blank=True,
                default="(&(objectClass=inetOrgPerson)(uid=%s))",
                max_length=512,
            ),
        ),
        migrations.AddField(
            model_name="integrationconfig",
            name="ldap_login_attr",
            field=models.CharField(blank=True, default="uid", max_length=64),
        ),
    ]
