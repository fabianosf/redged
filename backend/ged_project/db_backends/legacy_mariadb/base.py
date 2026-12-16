"""MariaDB/MySQL backend for servers below Django 5 default minimum (e.g. MariaDB 10.2 GED)."""

from functools import cached_property

from django.db.backends.mysql.base import DatabaseWrapper as MySQLDatabaseWrapper
from django.db.backends.mysql.features import DatabaseFeatures


class LegacyMariaDBDatabaseFeatures(DatabaseFeatures):
    @cached_property
    def minimum_database_version(self):
        if self.connection.mysql_is_mariadb:
            return (10, 2)
        return (5, 7)

    @cached_property
    def can_return_columns_from_insert(self):
        # Django 5.2 assume INSERT ... RETURNING em qualquer MariaDB; so existe a partir da 10.5.
        if self.connection.mysql_is_mariadb:
            return self.connection.mysql_version >= (10, 5)
        return False


class DatabaseWrapper(MySQLDatabaseWrapper):
    features_class = LegacyMariaDBDatabaseFeatures
