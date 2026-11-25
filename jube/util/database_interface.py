# JUBE Benchmarking Environment
# Copyright (C) 2008-2026
# Forschungszentrum Juelich GmbH, Juelich Supercomputing Centre
# http://www.fz-juelich.de/jsc/jube
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program.  If not, see <http://www.gnu.org/licenses/>.
"""Database Interface"""

import jube.log
import jube.conf
import os
import sqlite3

LOGGER = jube.log.get_logger(__name__)


class Database_Interface(object):

    """Interface to run all database options"""

    def __init__(self, name=jube.conf.DATABASE_FILENAME):
        """Initialize the database object with given name"""
        self._name = name

    def connect(self):
        """Create the database connection to execute queries"""
        self._connection = sqlite3.connect(self._name)
        self._connection.isolation_level = None
        self._cursor = self._connection.cursor()
        # Support foreign key for 'ON DELETE CASCADE'
        self._cursor.execute("PRAGMA foreign_keys = ON")

    def disconnect(self):
        """Close the database connection"""
        self._connection.close()

    def create_database(self):
        """Running queries to create all tables in the database"""
        path = os.path.join(jube.util.__path__[0], "sql_create_queries.sql")
        with open(path, "r") as sql_file:
            sql_queries = sql_file.read()

        try:
            self._cursor.executescript(sql_queries)
        except sqlite3.Error as er:
            LOGGER.warning(str(er))
            raise RuntimeError("Something went wrong when creating the "
                               "database: {0}".format(er))

    def create_database_table(self, name, data, primekeys):
        """Create database table and fill with given data"""
        # Create execute query
        columns = ", ".join([f"{k} {t}" for k, t in data.items()])
        primary_key = ", ".join(primekeys)
        query = f"CREATE TABLE IF NOT EXISTS {name} ({columns}"
        if primary_key:
            query += f", PRIMARY KEY ({primary_key})"
        query += ")"

        # Create result database
        self._cursor.execute(query)

    def pragma(self, statement, table_name):
        """Execute a query get information about the database"""
        self._cursor.execute(f"PRAGMA {statement}('{table_name}')")
        rows = self._cursor.fetchall()

        return rows

    def insert(self, table_name, data, addition=None):
        """Execute a query to add data to the table with the given name"""
        columns = ", ".join(data.keys())
        values = tuple(data.values())

        query = "INSERT"
        if addition:
            query += f" OR {addition}"
        query += f" INTO {table_name} ({columns}) VALUES ({', '.join(['?'] * len(data))})"

        self._cursor.execute(query, values)

        return self._cursor.lastrowid

    def select(self, table_name, columns=None, condition=None):
        """Execute a query to get data from the column of the table with the given name"""
        if columns is None:
            columns = "*"
        else:
            columns = ", ".join(columns)

        query = f"SELECT {columns} FROM {table_name}"
        params = []

        if condition:
            where_clauses = []
            for col, val in condition.items():
                where_clauses.append(f"{col} = ?")
                params.append(val)
            query += " WHERE " + " AND ".join(where_clauses)

        self._cursor.execute(query, params)
        rows = self._cursor.fetchall()

        return rows

    def update(self, table_name, data, condition=None):
        """Execute a query to update data for the given condition in the given table"""
        columns = ", ".join(f"{column} = ?" for column in data.keys())
        values = list(data.values())

        query = f"UPDATE {table_name} SET {columns}"

        if condition:
            where_clauses = []
            for col, val in condition.items():
                where_clauses.append(f"{col} = ?")
                values.append(val)
            query += " WHERE " + " AND ".join(where_clauses)

        self._cursor.execute(query, values)

    def delete(self, table_name, condition=None):
        """Execute a query to delete the data for the given condition in the given table"""
        query = f"DELETE FROM {table_name}"
        params = []
        if condition:
            where_clauses = []
            for col, val in condition.items():
                where_clauses.append(f"{col} = ?")
                params.append(val)
            query += " WHERE " + " AND ".join(where_clauses)

        self._cursor.execute(query, params)

    def alter_table(self, statement, table_name, columns):
        """Execute queries to delete/add the given columns in the given table"""
        for column in columns:
            query = f"ALTER TABLE {table_name} {statement}"
            query += f" COLUMN {column}"

            self._cursor.execute(query)

    def start_transaction(self):
        """Start the transaction"""
        self._connection.execute("BEGIN")

    def commit_transaction(self):
        """Finish the transaction and submit the changes"""
        self._connection.commit()

    def rollback_transaction(self):
        """Finish the transaction and undo the changes"""
        self._connection.rollback()
