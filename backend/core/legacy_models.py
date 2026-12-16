"""Unmanaged models mirroring web2py auth tables on MariaDB GED_DB."""

from django.db import models


class LegacyAuthUser(models.Model):
    id = models.AutoField(primary_key=True)
    first_name = models.CharField(max_length=128, blank=True)
    last_name = models.CharField(max_length=128, blank=True)
    email = models.CharField(max_length=512, blank=True)
    password = models.CharField(max_length=512)
    registration_key = models.CharField(max_length=512, blank=True)
    reset_password_key = models.CharField(max_length=512, blank=True)
    registration_id = models.CharField(max_length=512, blank=True)

    class Meta:
        managed = False
        db_table = "auth_user"


class LegacyAuthGroup(models.Model):
    id = models.AutoField(primary_key=True)
    role = models.CharField(max_length=512)
    description = models.TextField(blank=True)

    class Meta:
        managed = False
        db_table = "auth_group"


class LegacyAuthMembership(models.Model):
    id = models.AutoField(primary_key=True)
    user = models.ForeignKey(
        LegacyAuthUser,
        db_column="user_id",
        on_delete=models.DO_NOTHING,
        related_name="memberships",
    )
    group = models.ForeignKey(
        LegacyAuthGroup,
        db_column="group_id",
        on_delete=models.DO_NOTHING,
        related_name="memberships",
    )

    class Meta:
        managed = False
        db_table = "auth_membership"
