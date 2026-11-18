.. # JUBE Benchmarking Environment
   # Copyright (C) 2008-2024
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

.. index:: transition jube 2 to jube 3

.. _transition:

Transition: JUBE 2 to JUBE 3
====================================

.. highlight:: bash
   :linenothreshold: 5

.. index:: what is the biggest change

What is the biggest change?
~~~~~~~~~~~~~~~~~~~~~~~~~~~~

Previously, JUBE wrote many small files to the file system during a benchmark run. These included  the ``configuration.xml`` and ``workpackage.xml`` files, one ``done`` file per workpackage and a temporary ``done`` file per ``<do>``-operation within a workpackage. Now, the content of all these files is stored in a separate (SQLite) database for each benchmark run.

.. index:: advantages of the change

Advantages of the change
~~~~~~~~~~~~~~~~~~~~~~~~~~~~

Storing this data in a database eliminates the constant writing of many small files and improves performance and storage requirements, especially for benchmarks with many workpackages. On average, JUBE now requires only about a third of the previous disk space and runs approximately three times faster in serial execution. In addition to these efficiency gains, the database also improves data consistency and persistency.

.. index:: what does this mean for you

What does this mean for you?
~~~~~~~~~~~~~~~~~~~~~~~~~~~~

**Benchmarks created with older JUBE versions (<= 2.7.1)**

Benchmarks created with an older JUBE version (<= 2.7.1) are automatically converted to the new database scheme the first time you run any of the following commands on them: ``comment``, ``analyse``, ``result``, ``continue``, ``gui``, ``status``, ``remove``, ``output``, ``tag``  or ``info -i``. This conversion cannot be undone and the XML files (``configuration.xml`` and ``workpackage.xml``) as well as the ``done`` files will no longer be available afterwards.

You therefore need to decide between the following two options:

1. Our recommendation: If you want to keep old benchmark runs fully unchanged for reproducibility and preserve the XML files, do not run any of those commands with the new version on those old benchmarks. Instead, continue to use an old JUBE version (<= 2.7.1) for all JUBE commands that you want to execute on those benchmarks. While a few commands in version 3.0.0 (e.g. ``info`` without ``-i`` or ``log``) do not trigger the conversion, we do not recommend running them on old benchmarks.
2. Alternative: Run one of the JUBE commands listed above with version 3.0.0 on an old benchmark to convert the data to the new database scheme. JUBE will then prompt you to confirm or decline the conversion. You should consider creating a backup before triggering the conversion.

**Inspecting configuration and workpackage data**

As the ``configuration.xml`` and ``workpackage.xml`` files are automatically converted to the database, it will no longer be possible to inspect these files. Instead, use the JUBE commands, e.g. ``output``, ``info``, ``tag`` or the new command ``gui``. If necessary, you can also inspect the database using SQLite commands.

- List all tables in the database:

  .. code-block:: bash

    sqlite3 bench_run/000000/jube_run_state.db '.tables'

- Show the contents of a specific table, e.g. ``Parameterset``:

  .. code-block:: bash

    sqlite3 -header -table bench_run/000000/jube_run_state.db 'SELECT * FROM Parameterset'
