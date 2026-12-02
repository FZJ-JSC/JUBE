<div align="center">
<img src="docs/logo/JUBE-Logo.svg" alt="JUBE" height="170em"/>
</div>

[![DOI](https://zenodo.org/badge/DOI/10.5281/zenodo.7534372.svg)](https://doi.org/10.5281/zenodo.7534372)
[![License: GPL v3](https://img.shields.io/badge/License-GPLv3-blue.svg)](https://www.gnu.org/licenses/gpl-3.0)

# What is JUBE?

The JUBE benchmarking environment provides a script-based framework for easily
creating benchmark and workflow sets, running those sets on different computer
systems, and evaluating the results.
It is actively developed by the [Juelich Supercomputing Centre](https://www.fz-juelich.de/en/ias/jsc).
It focuses on managing the complexity of combinatorial benchmarks and ensuring reproducibility of the benchmarks.
JUBE provides support for different workflows and the ability to use vendor-supplied platform configurations.
The benchmark configuration and scripts can be specified in either YAML or XML format.
JUBE is primarily designed for use on supercomputers with *scheduling* systems
like Slurm or PBS, but also works on laptops running Linux or MacOS operating systems.

## Transition: JUBE 2 to JUBE 3
### What is the biggest change?

Previously, JUBE wrote many small files to the file system during a benchmark run. These included  the ``configuration.xml`` and ``workpackage.xml`` files, one ``done`` file per workpackage and a temporary ``done`` file per ``<do>``-operation within a workpackage. Now, the content of all these files is stored in a separate (SQLite) database for each benchmark run.

### Advantages of the change

Storing this data in a database eliminates the constant writing of many small files and improves performance and storage requirements, especially for benchmarks with many workpackages. On average, JUBE now requires only about a third of the previous disk space and runs approximately three times faster in serial execution. In addition to these efficiency gains, the database also improves data consistency and persistency.

### What does this mean for you?

**Benchmarks created with older JUBE versions (<= 2.7.1)**

Benchmarks created with an older JUBE version (<= 2.7.1) are automatically converted to the new database scheme the first time you run any of the following commands on them: ``comment``, ``analyse``, ``result``, ``continue``, ``gui``, ``status``, ``remove``, ``output``, ``tag``  or ``info -i``. This conversion cannot be undone and the XML files (``configuration.xml`` and ``workpackage.xml``) as well as the ``done`` files will no longer be available afterwards.

You therefore need to decide between the following two options:

1. Our recommendation: If you want to keep old benchmark runs fully unchanged for reproducibility and preserve the XML files, do not run any of those commands with the new version on those old benchmarks. Instead, continue to use an old JUBE version (<= 2.7.1) for all JUBE commands that you want to execute on those benchmarks. While a few commands in version 3.0.0 (e.g. ``info`` without ``-i`` or ``log``) do not trigger the conversion, we do not recommend running them on old benchmarks.
2. Alternative: Run one of the JUBE commands listed above with version 3.0.0 on an old benchmark to convert the data to the new database scheme. JUBE will then prompt you to confirm or decline the conversion. You should consider creating a backup before triggering the conversion.

#### Inspecting configuration and workpackage data

As the ``configuration.xml`` and ``workpackage.xml`` files are automatically converted to the database, it will no longer be possible to inspect these files. Instead, use the JUBE commands, e.g. ``output``, ``info``, ``tag`` or the new command ``gui``. If necessary, you can also inspect the database using SQLite commands.

- List all tables in the database:

    ```bash
    sqlite3 bench_run/000000/jube_run_state.db '.tables'
    ```

- Show the contents of a specific table, e.g. ``Parameterset``:

    ```bash
    sqlite3 -header -table bench_run/000000/jube_run_state.db 'SELECT * FROM Parameterset'
    ```

## Documentation

JUBE is not (yet) available on `pypi` (it is work in progress).
The source code can be downloaded from any of the following places:
- [GitHub](https://github.com/FZJ-JSC/JUBE)
- [JSC JUBE Webpage](https://www.fz-juelich.de/en/ias/jsc/services/user-support/software-tools/jube/download)

JUBE can be installed using `pip` and needs *python 3.10* or higher.
You will also need *SQLite* version 3.35.0 (or higher). Installation instructions can be found [here](https://apps.fz-juelich.de/jsc/jube/docu/tutorial.html#installation).

The documentation for JUBE is split into Beginner Tutorial, Advanced Tutorial, 
FAQ, CLI, and Glossary and can be found in the 
**[User Guide](https://apps.fz-juelich.de/jsc/jube/docu/index.html)**.

In addition to the documentation, there are also 
[tutorial examples](examples)
which are described in the tutorials of the user guide and 
[benchmark examples](https://github.com/FZJ-JSC/jube-configs), which are curated
examples of JUBE benchmarks (the latter will be either replaced or 
updated/extended soon).

For more information on the design and architecture of JUBE, please refer to
this [paper](https://ebooks.iospress.nl/DOI/10.3233/978-1-61499-621-7-431).


## Community and Contributing

JUBE is an open-source project and we welcome your questions, discussions and contributions.
Questions can be asked directly to the JSC JUBE developers via mail to
[jube.jsc@fz-juelich.de](mailto:jube.jsc@fz-juelich.de) and issues can be
reported in the issue tracker.
We also welcome contributions in the form of pull requests.
Contributions can include anything from bug fixes and documentation to new features.

JUBE development is currently still taking place on an internal GitLab instance.
However, we are in a transition phase to move development to GitHub. The complete
move will take some time. In the meantime, we will decide individually how to
proceed with Pull Requests opened on GitHub. Before you start implementing new
features, we would recommended to contact us, as we still have several open
branches in GitLab.

- **[GitHub Issue Tracker](https://github.com/FZJ-JSC/JUBE/issues)**
- **[Github Discussions](https://github.com/FZJ-JSC/JUBE/discussions)**
- **[GitHub Pull Requests](https://github.com/FZJ-JSC/JUBE/pulls)**

Please ensure that your contributions to JUBE are compliant with the 
[contribution](CONTRIBUTING.md), 
[developer](https://apps.fz-juelich.de/jsc/jube/docu/devel.html) and
[community](CODE_OF_CONDUCT.md) guidelines.

# Citing JUBE

If you use JUBE in your work, please cite the
[software release](https://zenodo.org/records/7534372)
and the [paper](https://ebooks.iospress.nl/DOI/10.3233/978-1-61499-621-7-431).

# Acknowledgments

We gratefully acknowledge the support of the following research projects and 
institutions in the development of JUBE and for granting compute time to develop JUBE. 

- UNSEEN (BMWi project, ID: 03EI1004A-F)
- Gauss Centre for Supercomputing e.V. (www.gauss-centre.eu) and the John von
Neumann Institute for Computing (NIC) on the GCS Supercomputer JUWELS at
Jülich Supercomputing Centre (JSC)
