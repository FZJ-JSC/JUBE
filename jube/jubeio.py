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
"""Basic I/O module"""

import xml.etree.ElementTree as ET
import os
from jube.util.util import Queue
import jube.benchmark
import jube.substitute
import jube.parameter
import jube.fileset
import jube.pattern
import jube.workpackage
import jube.analyser
import jube.step
import jube.util.util
import jube.util.output
import jube.conf
import jube.result_types.syslog
import jube.result_types.table
import jube.result_types.database
import jube.result_types.figure
import jube.util.yaml_converter
import jube.util.database_interface
import sys
import re
import copy
import hashlib
import jube.log
from jube.util.version import StrictVersion
import ast
import time

LOGGER = jube.log.get_logger(__name__)


class Parser(object):

    """JUBE XML input file parser"""

    def __init__(self, filename, tags=None, include_path=None,
                 outpath=None, force=False, strict=False, command_name=None):
        self._filename = filename
        if include_path is None:
            include_path = list()
        self._include_path = include_path
        if tags is None:
            tags = set()
        self._tags = tags
        self._outpath = outpath
        self._force = force
        self._strict = strict
        self._command_name = command_name  # run, continue, analyse, ...

    @property
    def file_path_ref(self):
        """Return file path given by config file"""
        file_path_ref = os.path.dirname(self._filename)
        if len(file_path_ref) > 0:
            return file_path_ref
        else:
            return "."

    def load_benchmark_from_configuration(self, db, benchmark_folder, check_tags=True):
        """Return a benchmark out of xml- or database- configuration"""
        # Get benchmark out of xml configuration
        # DEPRECATED (BEGIN): Future versions will only use the database
        if self._filename.endswith("xml"):

            info_str = "The existing XML files used to store the configuration of the benchmark\n" \
                       "('configuration.xml' and 'workpackages.xml') as well as existing done files\n" \
                       "will be replaced by a database, which is the new internal default storage\n" \
                       "format since JUBE version 3.0.0.\n\n" \
                       "If you continue, the conversion to the database scheme will be triggered for\n"\
                       f"the benchmark directory\n\n" \
                       f"    '{benchmark_folder}'\n\n" \
                       "This automatic conversion will be removed in one of the next releases.\n\n" \
                       "Continue? (y/n):"
            inp = input(info_str)
            if not inp.startswith("y"):
                return None
            benchmark = self.benchmarks_from_xml(check_tags=True)[0]
            if benchmark is not None:
                # Only one single benchmark exist inside benchmarks
                benchmark = list(benchmark.values())[0]
            else:
                return None
            # Restore old benchmark id
            benchmark.id = int(os.path.basename(benchmark_folder))
            # Store benchmark information in database to delete xml-file
            benchmark.add_benchmark_configuration_to_database(outpath="..")
            benchmark.delete_xml_configuration()
            return benchmark
        # DEPRECATED (END): Future versions will only use the database
        # Get benchmark out of database configuration
        elif self._filename.endswith("db"):
            return self.benchmark_from_database(db)
        else:
            raise IOError('Configuration file "{0}" not valid.'
                          .format(self._filename))

    def benchmark_from_database(self, db):
        """Return a dict of benchmarks

        Here parametersets are global and accessible to all benchmarks defined
        in the corresponding Database file.
        """
        LOGGER.debug("Parsing {0}".format(self._filename))

        benchmark_id, name, comment, outpath, version, file_path_ref = \
            db.select("Benchmark")[0]

        # Check input file version
        if not self._check_input_file_version(version):
            return None
        
        tags = db.select("Tag", ["value"], {"benchmark_id": benchmark_id})
        tags = set(tag for tag, in tags)
        tag_docu = db.select("TagDocu", ["tag", "description"], {
                             "benchmark_id": benchmark_id})
        docu_dict = dict()
        for tag_name, description in tag_docu:
            docu_dict[tag_name] = description
        comment, outpath, file_path_ref = self._evaluate_benchmark_attributes(
            comment, outpath, file_path_ref)

        parametersets = self._extract_parametersets_from_database(
            db, benchmark_id)
        substitutesets = self._extract_substitutesets_from_database(
            db, benchmark_id)
        filesets = self._extract_filesets_from_database(db, benchmark_id)
        patternsets = self._extract_patternsets_from_database(db, benchmark_id)
        steps = self._extract_steps_from_database(db, benchmark_id)
        analyser = self._extract_analysers_from_database(db, benchmark_id)
        results, results_order = self._extract_results_from_database(
            db, benchmark_id)

        benchmark = jube.benchmark.Benchmark(name, outpath,
                                             parametersets, substitutesets,
                                             filesets, patternsets, steps,
                                             analyser, results, results_order,
                                             comment, tags, docu_dict,
                                             file_path_ref, version)
        benchmark.id = benchmark_id
        return benchmark

    def benchmarks_from_xml(self, check_tags=True):
        """Return a dict of benchmarks

        Here parametersets are global and accessible to all benchmarks defined
        in the corresponding XML file.
        """
        benchmarks = dict()
        LOGGER.debug("Parsing {0}".format(self._filename))

        if not os.path.isfile(self._filename):
            raise IOError('Benchmark configuration file not found: "{0}"'
                          .format(self._filename))

        tree = self._tree_from_file(self._filename)

        # Check compatible terminal encoding: In some cases, the terminal env.
        # only allow ascii based encoding, print and filesystem operation will
        # be broken if there is a special char inside the input file.
        # In such cases the encode will stop, using an UnicodeEncodeError
        try:
            xml = jube.util.output.element_tree_tostring(tree.getroot(),
                                                         encoding="UTF-8")
            xml.encode(sys.getfilesystemencoding())
        except UnicodeEncodeError as uee:
            raise ValueError("Your terminal only allows '{0}' encoding. {1}"
                             .format(sys.getfilesystemencoding(), str(uee)))

        # Check input file version
        version = Parser._get_attr(tree.getroot(), "version")
        if not self._check_input_file_version(version):
            return None, list(), list()

        # DEPRECATED: check_tags no longer allowed at global level, only in tags
        valid_tags = ["selection", "include-path", "parameterset", "benchmark", "tags",
                      "substituteset", "fileset", "include", "patternset", "check_tags"]

        # Save init include path (from command line)
        init_include_path = list(self._include_path)

        # Preprocess xml-tree, this must be done multiple times because of
        # recursive include structures
        changed = True
        counter = 0
        while changed and counter < jube.conf.PREPROCESS_MAX_ITERATION:
            # Reset variables
            only_bench = set()
            not_bench = set()
            local_tree = copy.deepcopy(tree)
            self._include_path = list(init_include_path)
            counter += 1
            LOGGER.debug("  --> Preprocess run {0} <--".format(counter))

            LOGGER.debug("  Remove invalid tags")
            LOGGER.debug("    Available tags: {0}"
                         .format(jube.conf.DEFAULT_SEPARATOR.join(
                             self._tags)))
            Parser._remove_invalid_tags(local_tree.getroot(), self._tags)

            # Read selection area
            for selection_tree in local_tree.findall("selection"):
                new_only_bench, new_not_bench, new_tags = \
                    Parser._extract_selection(selection_tree)
                self._tags.update(new_tags)
                only_bench.update(new_only_bench)
                not_bench.update(new_not_bench)

            LOGGER.debug("  Remove invalid tags")
            LOGGER.debug("    Available tags: {0}"
                         .format(jube.conf.DEFAULT_SEPARATOR.join(
                             self._tags)))
            # Reset tree, because selection might add additional tags
            local_tree = copy.deepcopy(tree)
            Parser._remove_invalid_tags(local_tree.getroot(), self._tags)

            # Read include-path
            for include_path_tree in local_tree.findall("include-path"):
                self._extract_include_path(include_path_tree)

            # Add env var based include path
            self._include_path += Parser._read_envvar_include_path()

            # Add local dir to include path
            self._include_path += [self.file_path_ref]

            # Preprocess xml-tree
            LOGGER.debug("  Preprocess xml tree")
            for path in self._include_path:
                LOGGER.debug("    path: {0}".format(path))

            changed = self._preprocessor(tree.getroot())
            if changed:
                LOGGER.debug("  New tags might be included, start " +
                             "additional include-preprocess run.")
            else:
                LOGGER.debug("  No preprocessing changes were detected, stop" +
                             " additional include-preprocess runs.")
        # Save the current tree before removing the invalid tags to preserve all available tags
        tag_tree = copy.deepcopy(tree)

        # Rerun removing invalid tags
        LOGGER.debug("  Remove invalid tags")
        LOGGER.debug("    Available tags: {0}"
                     .format(jube.conf.DEFAULT_SEPARATOR.join(self._tags)))
        Parser._remove_invalid_tags(tree.getroot(), self._tags)

        # Check tags
        for element in tree.getroot():
            Parser._check_tag(element, valid_tags)

        # Check for remaining <include> tags
        node = jube.util.util.get_tree_element(tree.getroot(),
                                               tag_path="include")

        if node is not None:
            raise ValueError(("Remaining include element found, which " +
                              "was not replaced (e.g. due to a missing " +
                              "include-path):\n" +
                              '<include from="{0}" ... />')
                             .format(node.attrib["from"]))

        # DEPRECATED: check_tags no longer allowed at global level, only in tags
        # Read all global check_tags and check if necessary tags are given
        if check_tags:
            self._control_check_tags(tree.getroot())

        # Read out tag documentation in tags-tag
        self._tag_docu = self._extract_tags(tag_tree.getroot(), check_tags)

        LOGGER.debug("  Preprocess done")

        # Read all global parametersets
        global_parametersets = self._extract_parametersets(tree)
        # Read all global substitutesets
        global_substitutesets = self._extract_substitutesets(tree)
        # Read all global filesets
        global_filesets = self._extract_filesets(tree)
        # Read all global patternsets
        global_patternsets = self._extract_patternsets(tree)

        # At this stage we iterate over benchmarks
        benchmark_list = tree.findall("benchmark")
        for benchmark_tree in benchmark_list:
            self._benchmark_preprocessor(benchmark_tree)
            benchmark = self._create_benchmark(benchmark_tree,
                                               global_parametersets,
                                               global_substitutesets,
                                               global_filesets,
                                               global_patternsets, version)
            benchmarks[benchmark.name] = benchmark
        return benchmarks, list(only_bench), list(not_bench)

    def _check_input_file_version(self, version):
        if (version is not None) and (not self._force):
            if StrictVersion(version) > StrictVersion(jube.conf.JUBE_VERSION):
                if self._strict:
                    error_str = ('Benchmark file "{0}" was created using ' +
                                 "a newer version of JUBE ({1}).\nCurrent " +
                                 "JUBE version ({2}) might not be compatible" +
                                 ". Due to strict mode, further execution " +
                                 "was stopped.").format(
                                     self._filename, version,
                                     jube.conf.JUBE_VERSION)
                    raise ValueError(error_str)
                else:
                    info_str = ('Benchmark file "{0}" was created using a ' +
                                "newer version of JUBE ({1}).\nCurrent JUBE " +
                                "version ({2}) might not be compatible." +
                                "\nContinue? (y/n):").format(
                                    self._filename, version,
                                    jube.conf.JUBE_VERSION)
                    inp = input(info_str)
                    if not inp.startswith("y"):
                        return False
        return True

    @staticmethod
    def _check_valid_tags(element, tags):
        """Check if element contains only valid tags"""
        return jube.util.util.valid_tags(Parser._get_attr(element, "tag"), tags)

    @staticmethod
    def _get_attr(elem, key, default=None, strip=True):
        v = elem.get(key, default)
        return v.strip() if strip and isinstance(v, str) else v

    @staticmethod
    def _remove_invalid_tags(etree, tags):
        """Remove tags which contain an invalid tags-attribute"""
        children = list(etree)
        for child in children:
            if not Parser._check_valid_tags(child, tags):
                etree.remove(child)
                continue
            Parser._remove_invalid_tags(child, tags)

    def _preprocessor(self, etree):
        """Preprocess the xml-file by replacing include-tags"""
        children = list(etree)
        new_children = list()
        include_index = 0
        changed = False
        for child in children:
            # Replace include tags
            if ((child.tag == "include") and
                    Parser._check_valid_tags(child, self._tags)):
                filename = Parser._attribute_from_element(child, "from")
                path = Parser._get_attr(child, "path", ".")
                if path == "":
                    path = "."
                try:
                    file_path = self._find_include_file(filename)
                    include_tree = ET.parse(file_path)
                    # Find external nodes
                    includes = include_tree.findall(path)
                except ValueError:
                    includes = list()
                except ET.ParseError:
                    LOGGER.error("Error while parsing {0}:".format(file_path))
                    raise
                if len(includes) > 0:
                    # Remove include-node
                    etree.remove(child)
                    # Insert external nodes
                    for include in includes:
                        etree.insert(include_index, include)
                        include_index += 1
                        new_children.append(include)
                    include_index -= 1
                    changed = True
            else:
                new_children.append(child)
            include_index += 1
        for child in new_children:
            changed = self._preprocessor(child) or changed
        return changed

    def _benchmark_preprocessor(self, benchmark_etree):
        """Preprocess the xml-tree of given benchmark."""
        LOGGER.debug("  Preprocess benchmark xml tree")

        # Search for <use from=""></use> and load external set
        uses = jube.util.util.get_tree_elements(benchmark_etree, "use")
        files = dict()
        for use in uses:
            from_str = Parser._get_attr(use, "from", "")
            if (use.text is not None) and (use.text.strip() != "") and \
               (from_str != ""):
                hash_val = hashlib.md5(from_str.encode()).hexdigest()
                if hash_val not in files:
                    files[hash_val] = set()

                set_names = [element.strip() for element
                             in use.text.split(jube.conf.DEFAULT_SEPARATOR)]

                for file_str in from_str.split(jube.conf.DEFAULT_SEPARATOR):
                    parts = file_str.strip().split(":")
                    filename = parts[0].strip()
                    if filename == "":
                        filename = self._filename
                    alt_set_names = set([element.strip()
                                         for element in parts[1:]])
                    if len(alt_set_names) == 0:
                        alt_set_names = set(set_names)
                    for name in alt_set_names:
                        files[hash_val].add((filename, name))

                # Replace set-name with an internal one
                use.text = jube.conf.DEFAULT_SEPARATOR.join(
                    ["jube_{0}_{1}".format(hash_val, name) for name in set_names])

        # Create new xml elements
        for fileid in files:
            for filename, name in files[fileid]:
                set_type = self._find_set_type(filename, name)
                set_etree = ET.SubElement(benchmark_etree, set_type)
                set_etree.attrib["name"] = "jube_{0}_{1}".format(fileid, name)
                set_etree.attrib["init_with"] = "{0}:{1}".format(
                    filename, name)
                LOGGER.debug("    Created new <{0}>: jube_{1}_{2}".format(
                    set_type, fileid, name))

    def _find_include_file(self, filename):
        """Search for filename in include-paths and return resulting path"""
        for path in self._include_path:
            file_path = os.path.join(path, filename)
            if os.path.exists(file_path):
                break
        else:
            raise ValueError(('"{0}" not found in possible ' +
                              "include paths").format(filename))
        return file_path

    def _find_set_type(self, filename, name):
        """Search for the set-type inside given file"""
        LOGGER.debug(
            '    Searching for type of "{0}" in {1}'.format(name, filename))
        file_path = self._find_include_file(filename)
        etree = self._tree_from_file(file_path).getroot()
        Parser._remove_invalid_tags(etree, self._tags)
        found_set = jube.util.util.get_tree_elements(
            etree, attribute_dict={"name": name})

        found_set = [set_etree for set_etree in found_set
                     if set_etree.tag in ("parameterset", "substituteset",
                                          "fileset", "patternset")]

        if len(found_set) > 1:
            raise ValueError(('name="{0}" can be found multiple times ' +
                              'inside "{1}"').format(name, file_path))
        elif len(found_set) == 0:
            raise ValueError(('name="{0}" not found inside ' +
                              '"{1}"').format(name, file_path))
        else:
            return found_set[0].tag

    def load_benchmark_info(self, benchmark_id):
        """Return benchmark info out of xml- or database- configuration"""
        # Get benchmark out of xml configuration
        # DEPRECATED (BEGIN): Future versions will only use the database
        if self._filename.endswith("xml"):
            return self.benchmark_info_from_xml()
        # DEPRECATED (END): Future versions will only use the database
        # Get benchmark out of database configuration
        elif self._filename.endswith("db"):
            return self.benchmark_info_from_database(benchmark_id)
        else:
            raise IOError('Configuration file "{0}" not valid.'
                          .format(self._filename))

    def benchmark_info_from_database(self, benchmark_id, db=None):
        """Return name, comment and available tags of first benchmark
        found in database"""
        # Create a database connection if not already done
        if db is None:
            db = jube.util.database_interface.Database_Interface(
                self._filename)
        db.connect()

        # Extract tags out of database
        tags = db.select("Tag", ["value"], {"benchmark_id": benchmark_id})
        tags = [tag for tag, in tags]

        # Extract name and comment out of database
        name, comment = db.select("Benchmark", ["name", "comment"], {
                                  "benchmark_id": benchmark_id})[0]
        comment = "" if comment is None else comment
        comment = re.sub(r"\s+", " ", comment).strip()
        db.disconnect()
        return name, comment, tags

    def benchmark_info_from_xml(self):
        """Return name, comment and available tags of first benchmark
        found in file"""
        # DEPRECATED (Full function): Future versions will no longer support XML files
        tree = ET.parse(self._filename).getroot()
        tags = set()
        for tag_etree in jube.util.util.get_tree_elements(tree,
                                                          "selection/tag"):
            if tag_etree.text is not None:
                tags.update(set([tag.strip() for tag in
                                 tag_etree.text.split(
                                     jube.conf.DEFAULT_SEPARATOR)]))
        benchmark_etree = jube.util.util.get_tree_element(tree, "benchmark")
        if benchmark_etree is None:
            raise ValueError('benchmark-tag not found in "{0}"'.format(
                self._filename))
        name = Parser._attribute_from_element(benchmark_etree, "name")
        comment_element = benchmark_etree.find("comment")
        if comment_element is not None:
            comment = comment_element.text
            if comment is None:
                comment = ""
        else:
            comment = ""
        comment = re.sub(r"\s+", " ", comment).strip()
        return name, comment, tags

    def analyse_result_from_xml(self):
        """Read existing analyse out of xml-file"""
        LOGGER.debug("Parsing {0}".format(self._filename))
        try:
            tree = ET.parse(self._filename).getroot()
        except ET.ParseError as pe:
            LOGGER.error(
                "Parsing error while reading existing analysis: " +
                "{0}".format(pe))
            return None
        analyse_result = dict()
        analyser = jube.util.util.get_tree_elements(tree, "analyzer")
        analyser += jube.util.util.get_tree_elements(tree, "analyser")
        for analyser_etree in analyser:
            analyser_name = Parser._attribute_from_element(
                analyser_etree, "name")
            analyse_result[analyser_name] = dict()
            for step_etree in analyser_etree:
                Parser._check_tag(step_etree, ["step"])
                step_name = Parser._attribute_from_element(
                    step_etree, "name")
                analyse_result[analyser_name][step_name] = dict()
                for workpackage_etree in step_etree:
                    Parser._check_tag(workpackage_etree, ["workpackage"])
                    wp_id = int(Parser._attribute_from_element(
                        workpackage_etree, "id"))
                    analyse_result[analyser_name][step_name][wp_id] = dict()
                    for pattern_etree in workpackage_etree:
                        Parser._check_tag(pattern_etree, ["pattern"])
                        pattern_name = \
                            Parser._attribute_from_element(
                                pattern_etree, "name")
                        pattern_type = \
                            Parser._attribute_from_element(
                                pattern_etree, "type")
                        value = pattern_etree.text
                        if value is not None:
                            value = value.strip()
                        else:
                            value = ""
                        value = jube.util.util.convert_type(pattern_name,
                                                            pattern_type,
                                                            value)
                        analyse_result[analyser_name][step_name][
                            wp_id][pattern_name] = value
        return analyse_result

    def load_workpackages_from_configuration(self, benchmark, db):
        """Read existing workpackage data out of xml- or database- configuration"""
        # Get workpackages out of xml configuration
        # DEPRECATED (BEGIN): Future versions will only use the database
        if self._filename.endswith("xml"):
            workpackages, work_stat = self.workpackages_from_xml(benchmark)
            # Store workpackage information to delete xml-file
            for step_name, step_workpackages in workpackages.items():
                for workpackage in step_workpackages:
                    workpackage.add_information_to_database(db)
            benchmark.delete_xml_workpackages()
            return workpackages, work_stat
        # DEPRECATED (END): Future versions will only use the database
        # Get workpackages out of database configuration
        elif self._filename.endswith("db"):
            return self.workpackages_from_database(benchmark, db)
        else:
            raise IOError('Configuration file "{0}" not valid.'
                          .format(self._filename))

    def workpackages_from_database(self, benchmark, db):
        """Read existing workpackage data out of database"""
        work_list = Queue()
        tmp = dict()

        # parents_tmp: Dict workpackage_id => list of parent_workpackage_ids
        parents_tmp = dict()
        iteration_siblings_tmp = dict()
        found_workpackages = dict()
        if not os.path.isfile(self._filename):
            raise IOError('Workpackage database file not found: "{0}"'
                          .format(self._filename))
        # Get all available workpackages
        workpackages = db.select("Workpackage")
        max_id = -1
        for workpackage in workpackages:
            workpackage_id, iteration, cycle, step_name, status, done_time = workpackage
            max_id = max(max_id, workpackage_id)

            step = benchmark.steps[step_name]

            # Extract used parametersets
            parameterset = jube.parameter.Parameterset()
            parameter_names = []
            parameters = db.select("SelectedParameter", None, {
                                   "workpackage_id": workpackage_id})
            for parameter in parameters:
                iid, workpackage_id, selected, idx = parameter
                iid, name, datatype, export, unit, mode, separator, update_mode, \
                    duplicate, value, parameterset_name = \
                    db.select("Parameter", None, {"parameter_id": iid})[0]
                parameter_names.append(name)
                parameter = jube.parameter.Parameter.create_parameter(
                    name, value, separator, datatype, selected,
                    mode, unit, bool(export), update_mode=update_mode, idx=idx,
                    eval_helper=None, fixed=False, duplicate=duplicate)
                parameterset.add_parameter(parameter)

            tmp[workpackage_id] = jube.workpackage.Workpackage(benchmark, step,
                                                               parameter_names, parameterset, workpackage_id,
                                                               iteration, cycle, status, done_time)

            # Extract workpackage parents
            parents = db.select("WorkpackageParents", ["parent_workpackage_id"], {
                                "workpackage_id": workpackage_id})
            parents = [parent for parent, in parents]
            parents_tmp[workpackage_id] = parents
            if len(parents) == 0:
                work_list.put(tmp[workpackage_id])

            # Extract workpackage iteration siblings
            siblings = db.select("WorkpackageSibling", ["sibling_workpackage_id"], {
                                 "workpackage_id": workpackage_id})
            siblings = [sibling for sibling, in siblings]
            iteration_siblings_tmp[workpackage_id] = siblings

            # Extract operation status
            op_status = db.select("OperationStatus", ["status"], {
                                  "workpackage_id": workpackage_id})
            for operation_number, status in enumerate(op_status):
                tmp[workpackage_id].set_operation_status(
                    operation_number,  status[0])

            # Extract environment variables
            set_env, unset_env = self._extract_workpackage_env(
                db, workpackage_id)
            tmp[workpackage_id].env.update(set_env)
            tmp[workpackage_id].nonenv = unset_env
            for env_name in unset_env:
                if env_name in tmp[workpackage_id].env:
                    del tmp[workpackage_id].env[env_name]

        # Set workpackage counter to current id number
        jube.workpackage.Workpackage.id_counter = max_id + 1

        # Rebuild graph structure
        for workpackage_id in parents_tmp:
            for parent_id in parents_tmp[workpackage_id]:
                tmp[workpackage_id].add_parent(tmp[parent_id])
                tmp[parent_id].add_children(tmp[workpackage_id])

        # Rebuild sibling structure
        for workpackage_id in iteration_siblings_tmp:
            for sibling_id in iteration_siblings_tmp[workpackage_id]:
                tmp[workpackage_id].iteration_siblings.add(tmp[sibling_id])

        # Rebuild history
        done_list = list()
        while not work_list.empty():
            workpackage = work_list.get_nowait()
            history = jube.parameter.Parameterset()
            if workpackage.id in parents_tmp:
                for parent_id in parents_tmp[workpackage.id]:
                    history.add_parameterset(tmp[parent_id].parameterset)
            done_list.append(workpackage)
            for child in workpackage.children:
                all_done = True
                for parent in child.parents:
                    all_done = all_done and (parent in done_list)
                if all_done and (child not in done_list):
                    work_list.put(child)
            history.add_parameterset(workpackage.parameterset)
            workpackage.parameterset.add_parameterset(history)

        for workpackage_id, workpackage in tmp.items():
            # JUBE benchmark parameter
            workpackage.parameterset.add_parameterset(
                benchmark.get_jube_parameterset())
            # JUBE step parameter
            workpackage.parameterset.add_parameterset(
                workpackage.step.get_jube_parameterset())
            # JUBE workpackage parameter
            workpackage.parameterset.add_parameterset(
                workpackage.get_jube_parameterset())
            # Enable work_dir caching
            workpackage.allow_workpackage_dir_caching()
            jube_parameter = workpackage.parameterset.get_updatable_parameter(
                jube.parameter.JUBE_MODE)
            jube_parameter.parameter_substitution(
                additional_parametersets=[workpackage.parameterset],
                final_sub=True)
            workpackage.parameterset.update_parameterset(jube_parameter)
            # Update step parameter
            update_parameter = workpackage.parameterset.get_updatable_parameter(
                jube.parameter.STEP_MODE)
            if len(update_parameter) > 0:
                fixed_parameterset = workpackage.parameterset.copy()
                for parameter in update_parameter:
                    fixed_parameterset.delete_parameter(parameter)
                change = True
                while change:
                    change = False
                    update_parameter.parameter_substitution(
                        [fixed_parameterset])
                    if update_parameter.has_templates:
                        update_parameter = list(
                            update_parameter.expand_templates())[0]
                        change = True
                update_parameter.parameter_substitution(
                    [fixed_parameterset], final_sub=True)
                workpackage.parameterset.update_parameterset(update_parameter)

        # Store workpackage data
        work_stat = jube.util.util.WorkStat()
        for step_name in benchmark.steps:
            found_workpackages[step_name] = list()
        # First put started wps inside the queue
        for mode in ("only_started", "all"):
            for workpackage in tmp.values():
                if len(workpackage.parents) == 0:
                    if (mode == "only_started" and workpackage.started) or \
                       (mode == "all" and (not workpackage.queued)):
                        workpackage.queued = True
                        work_stat.put(workpackage)
                if mode == "all":
                    found_workpackages[workpackage.step.name].append(
                        workpackage)

        return found_workpackages, work_stat

    def _extract_workpackage_env(self, db, workpackage_id):
        """Extract workpackage env-information from database"""
        set_env = dict()
        unset_env = list()
        env_ids = db.select(
            "WorkpackageEnvironment",
            ["environment_id"],
            {"workpackage_id": workpackage_id},
        )
        env_ids = [env_id for (env_id,) in env_ids]
        for env_id in env_ids:
            _, env_name, value, env = db.select(
                "Environment", None, {"environment_id": env_id}
            )[0]
            if env:
                if value is not None:
                    set_env[env_name] = value
                    if ((set_env[env_name][0] == "'") or
                            ((set_env[env_name][0] == "u") and (set_env[env_name][1] == "'"))) and \
                            (set_env[env_name][-1] == "'"):
                        set_env[env_name] = ast.literal_eval(set_env[env_name])
            else:
                unset_env.append(env_name)
        return set_env, unset_env

    def workpackages_from_xml(self, benchmark):
        """Read existing workpackage data out of a xml-file"""
        # DEPRECATED (Full function): Future versions will no longer support XML files
        workpackages = dict()
        # tmp: Dict workpackage_id => workpackage
        tmp = dict()
        # parents_tmp: Dict workpackage_id => list of parent_workpackage_ids
        parents_tmp = dict()
        iteration_siblings_tmp = dict()
        work_list = Queue()
        LOGGER.debug("Parsing {0}".format(self._filename))
        if not os.path.isfile(self._filename):
            raise IOError('Workpackage configuration file not found: "{0}"'
                          .format(self._filename))
        tree = ET.parse(self._filename)
        max_id = -1
        for element in tree.getroot():
            Parser._check_tag(element, ["workpackage"])
            # Read XML-data
            (workpackage_id, step_name, parameterset, parents,
             iteration_siblings, iteration, cycle, set_env, unset_env) = \
                Parser._extract_workpackage_data(element)
            # Search for step
            step = benchmark.steps[step_name]
            parameter_names = [parameter.name for parameter in parameterset]
            tmp[workpackage_id] = \
                jube.workpackage.Workpackage(benchmark, step, parameter_names,
                                             parameterset, workpackage_id,
                                             iteration, cycle)
            max_id = max(max_id, workpackage_id)
            parents_tmp[workpackage_id] = parents
            iteration_siblings_tmp[workpackage_id] = iteration_siblings
            tmp[workpackage_id].env.update(set_env)
            tmp[workpackage_id].nonenv = unset_env
            for env_name in unset_env:
                if env_name in tmp[workpackage_id].env:
                    del tmp[workpackage_id].env[env_name]
            if len(parents) == 0:
                work_list.put(tmp[workpackage_id])

        # Set workpackage counter to current id number
        jube.workpackage.Workpackage.id_counter = max_id + 1

        # Rebuild graph structure
        for workpackage_id in parents_tmp:
            for parent_id in parents_tmp[workpackage_id]:
                tmp[workpackage_id].add_parent(tmp[parent_id])
                tmp[parent_id].add_children(tmp[workpackage_id])

        # Rebuild sibling structure
        for workpackage_id in iteration_siblings_tmp:
            for sibling_id in iteration_siblings_tmp[workpackage_id]:
                tmp[workpackage_id].iteration_siblings.add(tmp[sibling_id])

        # Rebuild history
        done_list = list()
        while not work_list.empty():
            workpackage = work_list.get_nowait()
            history = jube.parameter.Parameterset()
            if workpackage.id in parents_tmp:
                for parent_id in parents_tmp[workpackage.id]:
                    history.add_parameterset(tmp[parent_id].parameterset)
            done_list.append(workpackage)
            for child in workpackage.children:
                all_done = True
                for parent in child.parents:
                    all_done = all_done and (parent in done_list)
                if all_done and (child not in done_list):
                    work_list.put(child)
            history.add_parameterset(workpackage.parameterset)
            workpackage.parameterset.add_parameterset(history)

        # Add JUBE parameter
        for workpackage in tmp.values():
            # JUBE benchmark parameter
            workpackage.parameterset.add_parameterset(
                benchmark.get_jube_parameterset())
            # JUBE step parameter
            workpackage.parameterset.add_parameterset(
                workpackage.step.get_jube_parameterset())
            # JUBE workpackage parameter
            workpackage.parameterset.add_parameterset(
                workpackage.get_jube_parameterset())
            # Enable work_dir caching
            workpackage.allow_workpackage_dir_caching()
            jube_parameter = workpackage.parameterset.get_updatable_parameter(
                jube.parameter.JUBE_MODE)
            jube_parameter.parameter_substitution(
                additional_parametersets=[workpackage.parameterset],
                final_sub=True)
            workpackage.parameterset.update_parameterset(jube_parameter)
            # Update step parameter
            update_parameter = workpackage.parameterset.get_updatable_parameter(
                jube.parameter.STEP_MODE)
            if len(update_parameter) > 0:
                fixed_parameterset = workpackage.parameterset.copy()
                for parameter in update_parameter:
                    fixed_parameterset.delete_parameter(parameter)
                change = True
                while change:
                    change = False
                    update_parameter.parameter_substitution(
                        [fixed_parameterset])
                    if update_parameter.has_templates:
                        update_parameter = list(
                            update_parameter.expand_templates())[0]
                        change = True
                update_parameter.parameter_substitution(
                    [fixed_parameterset], final_sub=True)
                workpackage.parameterset.update_parameterset(update_parameter)

        # DEPRECATED (BEGIN): Future versions will not use done_files
        # Rebuild status of workpackage and operation for database
        for workpackage in tmp.values():
            # Check workpackage status for database
            # Check if done file exist (status = done)
            done_file = os.path.join(workpackage.workpackage_dir,
                                     jube.conf.WORKPACKAGE_DONE_FILENAME)
            done_file_exist = False
            if os.path.exists(done_file):
                if workpackage.status != "done":
                    workpackage.status = "done"
                done_file_exist = True
                with open(done_file, "r") as done_file_f:
                    done_time_str = done_file_f.read().strip()
                try:
                    # Nur zur Prüfung des Formats; das Ergebnis wird verworfen
                    time.strptime(done_time_str, "%Y-%m-%d %H:%M:%S")
                    workpackage.done_time = done_time_str
                except ValueError:
                    workpackage.done_time = time.strftime("%Y-%m-%d %H:%M:%S",
                                                          time.localtime(os.path.getmtime(done_file)))
                os.remove(done_file)
            if jube.conf.DEBUG_MODE and os.path.exists(done_file + "_DEBUG"):
                if workpackage.status != "done_debug":
                    workpackage.status = "done_debug"
                done_file_exist = True
                with open(done_file + "_DEBUG", "r") as done_file_f:
                    done_time_str = done_file_f.read().strip()
                try:
                    # Nur zur Prüfung des Formats; das Ergebnis wird verworfen
                    time.strptime(done_time_str, "%Y-%m-%d %H:%M:%S")
                    workpackage.done_time = done_time_str
                except ValueError:
                    workpackage.done_time = time.strftime("%Y-%m-%d %H:%M:%S",
                                                          time.localtime(os.path.getmtime(done_file)))
                os.remove(done_file + "_DEBUG")
            # Check if error file exist (status = error)
            error_file = os.path.join(workpackage.workpackage_dir,
                                      jube.conf.WORKPACKAGE_ERROR_FILENAME)
            if os.path.exists(error_file):
                if workpackage.status != "error":
                    workpackage.status = "error"
            # Check if workpackage directory exist (status = wait)
            if os.path.exists(workpackage.workpackage_dir):
                if workpackage.status == "open":
                    workpackage.status = "wait"
            # If done file existed print out deprecated warning
            if done_file_exist:
                LOGGER.warning(f"The done file in workpackage {workpackage.id} has been replaced by the database.")
        # DEPRECATED (END): Future versions will not use done_files

        # Store workpackage data
        work_stat = jube.util.util.WorkStat()
        for step_name in benchmark.steps:
            workpackages[step_name] = list()
        # First put started wps inside the queue
        for mode in ("only_started", "all"):
            for workpackage in tmp.values():
                if len(workpackage.parents) == 0:
                    if (mode == "only_started" and workpackage.started) or \
                       (mode == "all" and (not workpackage.queued)):
                        workpackage.queued = True
                        work_stat.put(workpackage)
                if mode == "all":
                    workpackages[workpackage.step.name].append(workpackage)

        return workpackages, work_stat

    @staticmethod
    def _extract_workpackage_data(workpackage_etree):
        """Extract workpackage information from etree

        Return workpackage id, name of step, local parameterset and list of
        parent ids
        """
        # DEPRECATED (Full function): Future versions will no longer support XML files
        valid_tags = ["step", "parameterset", "parents", "iteration_siblings",
                      "environment"]
        for element in workpackage_etree:
            Parser._check_tag(element, valid_tags)
        workpackage_id = int(Parser._attribute_from_element(
            workpackage_etree, "id"))
        step_etree = workpackage_etree.find("step")
        iteration = int(Parser._get_attr(step_etree, "iteration", "0"))
        cycle = int(Parser._get_attr(step_etree, "cycle", "0"))
        step_name = step_etree.text.strip()
        parameterset_etree = workpackage_etree.find("parameterset")
        if parameterset_etree is not None:
            parameters = Parser._extract_parameters(parameterset_etree)
        else:
            parameters = list()
        parameterset = jube.parameter.Parameterset()
        for parameter in parameters:
            parameterset.add_parameter(parameter)
        parents_etree = workpackage_etree.find("parents")
        if parents_etree is not None:
            parents = [int(parent) for parent in
                       parents_etree.text.split(",")]
        else:
            parents = list()
        siblings_etree = workpackage_etree.find("iteration_siblings")
        if siblings_etree is not None:
            iteration_siblings = set([int(sibling) for sibling in
                                      siblings_etree.text.split(",")])
        else:
            iteration_siblings = set([workpackage_id])
        environment_etree = workpackage_etree.find("environment")
        set_env = dict()
        unset_env = list()
        if environment_etree is not None:
            for env_etree in environment_etree:
                env_name = Parser._attribute_from_element(env_etree,
                                                          "name")
                if env_etree.tag == "env":
                    if env_etree.text is not None:
                        set_env[env_name] = env_etree.text.strip()
                        # string repr must be evaluated
                        if (set_env[env_name][0] == "'") or \
                            ((set_env[env_name][0] == "u") and
                             (set_env[env_name][1] == "'")) and \
                           (set_env[env_name][-1] == "'"):
                            set_env[env_name] = ast.literal_eval(
                                set_env[env_name])
                elif env_etree.tag == "nonenv":
                    unset_env.append(env_name)
        return (workpackage_id, step_name, parameterset, parents,
                iteration_siblings, iteration, cycle, set_env, unset_env)

    @staticmethod
    def _extract_selection(selection_etree):
        """Extract selection information from etree

        Return names of benchmarks and tags (set([only,...]),set([not,...]),
        set([tag, ...]))
        """
        LOGGER.debug("  Parsing <selection>")
        valid_tags = ["only", "not", "tag"]
        only_bench = list()
        not_bench = list()
        tags = set()
        for element in selection_etree:
            Parser._check_tag(element, valid_tags)
            separator = jube.conf.DEFAULT_SEPARATOR
            if element.text is not None:
                if element.tag == "only":
                    only_bench += element.text.split(separator)
                elif element.tag == "not":
                    not_bench += element.text.split(separator)
                elif element.tag == "tag":
                    tags.update(set([tag.strip() for tag in
                                     element.text.split(separator)]))
        only_bench = set([bench.strip() for bench in only_bench])
        not_bench = set([bench.strip() for bench in not_bench])
        return only_bench, not_bench, tags

    def _extract_include_path(self, include_path_etree):
        """Extract include-path paths from etree"""
        LOGGER.debug("  Parsing <include-path>")
        valid_tags = ["path"]
        paths = []
        if (include_path_etree.text) and len(include_path_etree.text.strip()) > 0:
            paths.append(include_path_etree.text.strip())
        for element in include_path_etree:
            # Skip include tags that have not yet been replaced to allow include
            if element.tag == "include":
                continue
            Parser._check_tag(element, valid_tags)
            path = element.text
            if path is None:
                raise ValueError('Empty "<path>" found')
            path = path.strip()
            if len(path) == 0:
                raise ValueError('Empty "<path>" found')
            paths.append(path)
        for path in paths:
            path = os.path.expandvars(os.path.expanduser(path))
            path = os.path.join(self.file_path_ref, path)
            self._include_path += [path]
            LOGGER.debug("    New path: {0}".format(path))

    @staticmethod
    def _read_envvar_include_path():
        """Add environment var include-path"""
        LOGGER.debug("  Read $JUBE_INCLUDE_PATH")
        if "JUBE_INCLUDE_PATH" in os.environ:
            return [include_path for include_path in
                    os.environ["JUBE_INCLUDE_PATH"].split(":")
                    if include_path != ""]
        else:
            return []

    def _control_check_tags(self, tree):
        """
        Check for given check_tags in the tree and check
        if required tags are set.
        """
        xml_check_tags = tree.findall("check_tags")
        check_tags = ""
        for element in xml_check_tags:
            check_tags += "(" + element.text + ")"
            if element != xml_check_tags[-1]:
                check_tags += " + "

        if check_tags != "":
            if not jube.util.util.valid_tags(check_tags, self._tags):
                raise ValueError("The following tag combination is required: "
                                 "{0}".format(check_tags.replace("|", " or ")
                                              .replace("+", " and ").replace("!", " not ")
                                              .replace("^", " xor ")))

    def _extract_tags(self, tree, check_tags=True):
        """
        Extract tag documentation from tree and control check_tags.
        Returns the tags with documentation found as dictionary.
        """
        valid_tags = ["tag", "check_tags"]
        tags = dict()
        forced = False
        for tags_tree in tree.findall("tags"):
            # control check tags
            if check_tags:
                self._control_check_tags(tags_tree)

            forced_str = Parser._get_attr(tags_tree, "forced", "false").lower()
            if forced_str not in ["true", "false"]:
                raise ValueError("Supported values for <tags forced>: true, false")
            forced = forced_str == "true" or forced

            # find tag documentation
            for element in tags_tree:
                Parser._check_tag(element, valid_tags)
                if element.tag == "tag" and element.text is not None:
                    tag_name = Parser._attribute_from_element(element, "name")
                    tag_docu = element.text.strip()
                    if tag_docu != "":
                        tags[tag_name] = tag_docu
                    else:
                        raise ValueError("The following tag description is empty: {0}"
                                         .format(tag_name))
                elif element.tag == "tag" and element.text is None:
                    tag_name = Parser._attribute_from_element(element, "name")
                    raise ValueError("The following tag description is empty: {0}"
                                     .format(tag_name))

        # Get all available tags to check if tags are documented and have matching tag
        all_tags = list()
        for element in tree.findall(".//*[@tag]"):
            found_tag = re.findall(r"[\w'-]+", element.attrib["tag"])
            all_tags.extend(found_tag)
        unused_tag_docu = list(set(tags.keys()) - set(all_tags))
        if len(unused_tag_docu) and self._command_name == "run":
            raise ValueError("Tag descriptions are only allowed for used tags. Tag: "
                             "'{0}' isn't used in the input file."
                             .format(", ".join(unused_tag_docu)))

        if forced:
            missing_tag_docu = list(set(all_tags) - set(tags.keys()))
            if len(missing_tag_docu):
                raise ValueError("The following tag description is required: "
                                 "{0}".format(", ".join(missing_tag_docu)))

        return tags

    def _evaluate_benchmark_attributes(self, comment, outpath, file_path_ref):
        """Add additionally context to variables"""
        if comment is None:
            comment = ""
        comment = re.sub(r"\s+", " ", comment).strip()

        outpath = os.path.expandvars(os.path.expanduser(outpath))
        # Add position of user to outpath
        outpath = os.path.normpath(os.path.join(self.file_path_ref, outpath))

        # File path reference for relative file location
        if file_path_ref is not None:
            file_path_ref = file_path_ref.strip()
            file_path_ref = \
                os.path.expandvars(os.path.expanduser(file_path_ref))
        else:
            file_path_ref = "."

        # Add position of user to file_path_ref
        file_path_ref = \
            os.path.normpath(os.path.join(self.file_path_ref, file_path_ref))

        return comment, outpath, file_path_ref

    def _create_benchmark(self, benchmark_etree, global_parametersets,
                          global_substitutesets, global_filesets,
                          global_patternsets, version):
        """Create benchmark from etree

        Return a benchmark
        """
        name = \
            Parser._attribute_from_element(benchmark_etree, "name")

        valid_tags = ["parameterset", "substituteset", "fileset", "step",
                      "comment", "patternset", "analyzer", "analyser",
                      "result"]
        for element in benchmark_etree:
            Parser._check_tag(element, valid_tags)

        comment_element = benchmark_etree.find("comment")
        if comment_element is not None:
            comment = comment_element.text
            if comment is None:
                comment = ""
        else:
            comment = ""
        comment = re.sub(r"\s+", " ", comment).strip()
        if self._outpath is None:
            outpath = Parser._attribute_from_element(benchmark_etree,
                                                     "outpath")
            outpath = os.path.expandvars(os.path.expanduser(outpath))
            # Add position of user to outpath
            outpath = os.path.normpath(
                os.path.join(self.file_path_ref, outpath))
        # Change runtime outpath if specified
        else:
            outpath = self._outpath

        file_path_ref = Parser._get_attr(benchmark_etree, "file_path_ref", ".")

        # Combine global and local sets
        parametersets = \
            Parser._combine_global_and_local_sets(
                global_parametersets,
                self._extract_parametersets(benchmark_etree))

        substitutesets = \
            Parser._combine_global_and_local_sets(
                global_substitutesets,
                self._extract_substitutesets(benchmark_etree))

        filesets = \
            Parser._combine_global_and_local_sets(
                global_filesets, self._extract_filesets(benchmark_etree))

        patternsets = \
            Parser._combine_global_and_local_sets(
                global_patternsets, self._extract_patternsets(benchmark_etree))

        # dict of local steps
        steps = self._extract_steps(benchmark_etree)

        # dict of local analysers
        analyser = self._extract_analysers(benchmark_etree)

        # dict of local results
        results, results_order = self._extract_results(benchmark_etree)

        # File path reference for relative file location
        file_path_ref = \
            os.path.expandvars(os.path.expanduser(file_path_ref))

        # Add position of user to file_path_ref
        file_path_ref = \
            os.path.normpath(os.path.join(self.file_path_ref, file_path_ref))

        benchmark = jube.benchmark.Benchmark(name, outpath,
                                             parametersets, substitutesets,
                                             filesets, patternsets, steps,
                                             analyser, results, results_order,
                                             comment, self._tags, self._tag_docu,
                                             file_path_ref, version)

        return benchmark

    @staticmethod
    def _combine_global_and_local_sets(global_sets, local_sets):
        """Combine global and local sets """
        result_sets = dict(global_sets)
        if set(result_sets) & set(local_sets):
            raise ValueError('"{0}" not unique'
                             .format(",".join([name for name in
                                               (set(result_sets) &
                                                set(local_sets))])))
        result_sets.update(local_sets)
        return result_sets

    def _extract_steps_from_database(self, db, benchmark_id):
        """Extract all steps from benchmark database

        Return a dict of steps, e.g. {"compile": Step(...), ...}
        """
        steps = dict()
        # Extract all steps
        steps_attributes = db.select(
            "Step", None, {"benchmark_id": benchmark_id})
        for step_attributes in steps_attributes:
            name, iterations, cycles, depend, export, \
                active, max_async, work_dir, suffix, \
                procs, shared, do_log_file, benchmark_id = step_attributes
            depend = set(val.strip() for val in
                         depend.split(jube.conf.DEFAULT_SEPARATOR) if val.strip())
            export = bool(export)
            active = str(active).lower()
            if do_log_file in ["None", "False", "false"]:
                do_log_file = None
            if do_log_file in ["True", "true"]:
                do_log_file = jube.conf.DO_LOG_FILENAME
            if shared == "":
                raise ValueError('Empty "shared" attribute in ' +
                                 "<step> found.")
            step = jube.step.Step(name, depend, iterations, work_dir,
                                  shared, export, max_async, active, suffix,
                                  cycles, procs, do_log_file)
            # Extract related operations
            ops = self._extract_operation_from_database(db, name)
            for op in ops:
                step.add_operation(op)
            uses = self._extract_uses_from_database(db, name)
            if uses:
                step.add_uses(uses)
            steps[step.name] = step
        return steps

    def _extract_operation_from_database(self, db, step_name):
        """Extract all operations from benchmark database

        Return a list of operations
        """
        ops = []
        ops_attributes = db.select("Operation", None, {"step_name": step_name})
        for op_attributes in ops_attributes:
            iid, do, error_fn, async_fn, stdout_fn, \
                stderr_fn, break_fn, active, shared, \
                work_dir, step_name = op_attributes
            active = str(active).lower()
            shared = bool(shared)
            operation = jube.step.Operation(do, async_fn, stdout_fn, stderr_fn,
                                            active, shared, work_dir, break_fn,
                                            error_fn, iid)
            ops.append(operation)
        return ops

    def _extract_uses_from_database(self, db, step_name):
        """Extract all used sets from benchmark database

        Return a list of sets
        """
        sets = []
        filesets = db.select("UsedFileset", None, {"step_name": step_name})
        for fileset in filesets:
            sets.append(fileset[0])
        paramsets = db.select("UsedParameterset", None,
                              {"step_name": step_name})
        for paramset in paramsets:
            sets.append(paramset[0])
        subsets = db.select("UsedSubstituteset", None,
                            {"step_name": step_name})
        for subset in subsets:
            sets.append(subset[0])
        return sets

    @staticmethod
    def _extract_steps(etree):
        """Extract all steps from benchmark

        Return a dict of steps, e.g. {"compile": Step(...), ...}
        """
        steps = dict()
        for element in etree.findall("step"):
            step = Parser._extract_step(element)
            if step.name in steps:
                raise ValueError('"{0}" not unique'.format(step.name))
            steps[step.name] = step
        return steps

    @staticmethod
    def _extract_step(etree_step):
        """Extract a step from etree

        Return name, list of contents (dicts), depend (list of strings).
        """
        valid_tags = ["use", "do"]

        name = Parser._attribute_from_element(etree_step, "name")
        LOGGER.debug('  Parsing <step name="{0}">'.format(name))
        tmp = Parser._get_attr(etree_step, "depend", "")
        try:
            iterations = int(Parser._get_attr(etree_step, "iterations", "1"))
        except ValueError:
            raise ValueError(f'Supported values for <step iterations> of step "{name}": integer values')
        alt_work_dir = Parser._get_attr(etree_step, "work_dir")
        export = Parser._get_attr(etree_step, "export", "false").lower()
        if export not in ["true", "false"]:
            raise ValueError(f'Supported values for <step export> of step "{name}": true, false')
        export = export == "true"
        max_wps = Parser._get_attr(etree_step, "max_async", "0")
        active = Parser._get_attr(etree_step, "active", "true")
        suffix = Parser._get_attr(etree_step, "suffix", "")
        try:
            cycles = int(Parser._get_attr(etree_step, "cycles", "1"))
        except ValueError:
            raise ValueError(f'Supported values for <step cycles> of step "{name}": integer values')
        try:
            procs = int(Parser._get_attr(etree_step, "procs", "1"))
        except ValueError:
            raise ValueError(f'Supported values for <step procs> of step "{name}": integer values')
        do_log_file = Parser._get_attr(etree_step, "do_log_file", "None")
        do_log_file = None if do_log_file == "None" else do_log_file
        do_log_file = None if do_log_file == "False" else do_log_file
        do_log_file = None if do_log_file == "false" else do_log_file
        do_log_file = jube.conf.DO_LOG_FILENAME if do_log_file == "True" else do_log_file
        do_log_file = jube.conf.DO_LOG_FILENAME if do_log_file == "true" else do_log_file
        shared_name = Parser._get_attr(etree_step, "shared")
        if shared_name == "":
            raise ValueError('Empty "shared" attribute in <step> found.')
        depend = set(val.strip() for val in
                     tmp.split(jube.conf.DEFAULT_SEPARATOR) if val.strip())

        step = jube.step.Step(name, depend, iterations, alt_work_dir,
                              shared_name, export, max_wps, active, suffix,
                              cycles, procs, do_log_file)
        for element in etree_step:
            Parser._check_tag(element, valid_tags)
            if element.tag == "do":
                async_filename = Parser._get_attr(element, "done_file")
                error_filename = Parser._get_attr(element, "error_file")
                break_filename = Parser._get_attr(element, "break_file")
                stdout_filename = Parser._get_attr(element, "stdout")
                stderr_filename = Parser._get_attr(element, "stderr")
                active = Parser._get_attr(element, "active", "true")
                shared_str = Parser._get_attr(element, "shared", "false").lower()
                alt_work_dir = Parser._get_attr(element, "work_dir")
                if shared_str.lower() == "true":
                    if shared_name is None:
                        raise ValueError('<do shared="true"> only allowed '
                                         "inside a <step> which has a shared "
                                         "region")
                    if procs != 1:
                        raise ValueError('<do shared="true"> not allowed ' +
                                         "inside a parallel <step>")
                    shared = True
                elif shared_str.lower() == "false":
                    shared = False
                else:
                    raise ValueError(f'Supported values for <do shared> in step "{name}": true, false')

                cmd = element.text
                if cmd is None:
                    cmd = ""
                operation = jube.step.Operation(cmd.strip(),
                                                async_filename,
                                                stdout_filename,
                                                stderr_filename,
                                                active,
                                                shared,
                                                alt_work_dir,
                                                break_filename,
                                                error_filename)
                step.add_operation(operation)
            elif element.tag == "use":
                step.add_uses(Parser._extract_use(element))
        return step

    def _extract_analysers_from_database(self, db, benchmark_id):
        """Extract all analyser from database"""
        analysers = dict()
        analyser_attributes = db.select(
            "Analyser", None, {"benchmark_id": benchmark_id})
        for analyse_attributes in analyser_attributes:
            name, reduce, benchmark_id = analyse_attributes
            reduce = bool(reduce)
            analyser = jube.analyser.Analyser(name, reduce)

            patterns = db.select("AnalyserPattern", ["patternset_name"], {
                                 "analyser_name": name})
            patterns = [pattern for pattern, in patterns]
            analyser.add_uses(patterns)
            file_objects = self._extract_analyser_files_from_database(db, name)
            for file_object in file_objects:
                file, step = file_object
                analyser.add_analyse(step, file)

            analysers[analyser.name] = analyser
        return analysers

    def _extract_analyser_files_from_database(self, db, analyser_name):
        """Extract all analyser files from database"""
        file_objects = []
        files = db.select("AnalyseFile", ["analysefile_id", "path"], {
                          "analyser_name": analyser_name})
        for file in files:
            iid, path = file
            file_obj = jube.analyser.Analyser.AnalyseFile(path)
            uses = db.select("AnalyseFilePattern", [
                             "patternset_name"], {"analysefile_id": iid})
            uses = [use for use, in uses]
            file_obj.add_uses(uses)
            step = db.select("AnalyseStep", ["step_name"], {
                             "analysefile_id": iid})[0][0]
            file_objects.append((file_obj, step))
        return file_objects

    @staticmethod
    def _extract_analysers(etree):
        """Extract all analyser from etree"""
        analysers = dict()
        analyser_tags = etree.findall("analyzer")
        analyser_tags += etree.findall("analyser")
        for element in analyser_tags:
            analyser = Parser._extract_analyser(element)
            if analyser.name in analysers:
                raise ValueError('"{0}" not unique'.format(analyser.name))
            analysers[analyser.name] = analyser
        return analysers

    @staticmethod
    def _extract_analyser(etree_analyser):
        """Extract an analyser from etree"""
        valid_tags = ["use", "analyse"]
        name = Parser._attribute_from_element(etree_analyser, "name")
        reduce_iteration = Parser._get_attr(etree_analyser, "reduce","true").lower()
        if reduce_iteration not in ["true", "false"]:
            raise ValueError(f'Supported values for <analyser reduce> in analyser "{name}": true, false')
        reduce_iteration = reduce_iteration == "true"
        analyser = jube.analyser.Analyser(name, reduce_iteration)
        LOGGER.debug('  Parsing <analyser name="{0}">'.format(name))
        for element in etree_analyser:
            Parser._check_tag(element, valid_tags)
            if element.tag == "analyse":
                step_name = Parser._attribute_from_element(element, "step")
                # If there are no files, just add a dummy element to the list
                if len(element) == 0:
                    analyser.add_analyse(step_name, None)
                for file_etree in element:
                    if (file_etree.text is None) or \
                            (file_etree.text.strip() == ""):
                        raise ValueError("Empty <file> found")
                    else:
                        use_text = Parser._get_attr(file_etree, "use")
                        if use_text is not None:
                            use_names = \
                                [use_name.strip() for use_name in
                                 use_text.split(jube.conf.DEFAULT_SEPARATOR)]
                        else:
                            use_names = list()
                        for filename in file_etree.text.split(
                                jube.conf.DEFAULT_SEPARATOR):
                            file_obj = jube.analyser.Analyser.AnalyseFile(
                                filename.strip())
                            file_obj.add_uses(use_names)
                            analyser.add_analyse(step_name, file_obj)
            elif element.tag == "use":
                analyser.add_uses(Parser._extract_use(element))
        return analyser

    def _extract_results_from_database(self, db, benchmark_id):
        """Extract all results from database"""
        results = dict()
        results_order = list()
        results_attributes = db.select("Result", ["result_id", "result_dir"], {
                                       "benchmark_id": benchmark_id})
        for result_attributes in results_attributes:
            iid, result_dir = result_attributes
            result = self._extract_subresult_from_database(db, iid, result_dir)
            uses = db.select("ResultAnalyser", [
                             "analyser_name"], {"result_id": iid})
            uses = [use for use, in uses]
            result.add_uses(uses)
            results[result.name] = result
            results_order.append(result.name)
        return results, results_order

    def _extract_subresult_from_database(self, db, result_id, result_dir):
        """Extract all tables, databases, syslogs and figures from database"""
        # Extract table results
        tables = db.select("ResultTable", None, {"result_id": result_id})
        for table in tables:
            name, style, separator, res_filter, transpose, sort, result_id = table
            transpose = bool(transpose)
            sort_names = [] if sort is None else sort.split(
                jube.conf.DEFAULT_SEPARATOR)
            result = jube.result_types.table.Table(name, style, separator,
                                                   sort_names, transpose, res_filter)
            result.result_dir = result_dir
            columns = db.select("ResultTableColumn", None,
                                {"table_name": name})
            for column in columns:
                iid, column_name, title, data_format, colw, name = column
                result.add_column(column_name, colw, data_format, title)
            return result
        # Extract database results
        databases = db.select("ResultDatabase", None, {"result_id": result_id})
        for database in databases:
            name, res_filter, file, result_id = database
            result = jube.result_types.database.Database(
                name, res_filter, primekeys=None, db_file=file)
            result.result_dir = result_dir
            keys = db.select("ResultDatabaseKey", None,
                             {"database_name": name})
            for key in keys:
                iid, key_name, title, data_format, is_primary, name = key
                is_primary = bool(is_primary)
                result.add_key(key_name, data_format, title, is_primary)
            return result
        # Extract syslog results
        syslogs = db.select("ResultSyslog", None, {"result_id": result_id})
        for syslog in syslogs:
            name, address, sys_format, res_filter, host, port, sort, result_id = syslog
            sort_names = [] if sort is None else sort.split(
                jube.conf.DEFAULT_SEPARATOR)
            result = jube.result_types.syslog.SysloggedResult(
                name, address, host, port, sys_format, sort_names, res_filter)
            keys = db.select("ResultSyslogKey", None, {"syslog_name": name})
            for key in keys:
                iid, key_name, title, data_format, syslog_name = key
                result.add_key(key_name, data_format, title)
            return result
        # Extract figure results
        figures = db.select("ResultFigure", None, {"result_id": result_id})
        for figure in figures:
            name, title, savefig, showfig, filter, result_id, nrows, ncols = figure
            showfig = bool(showfig)
            result = jube.result_types.figure.Figure(
                name, showfig, savefig, title, filter, nrows, ncols)
            result.result_dir = result_dir

            plots = db.select("ResultFigurePlot", None, {"figure_name": name})
            for plot in plots:
                iid, legend, xlabel, ylabel, xscale, yscale, figure_name = plot
                legend = bool(legend)

                db_data = db.select("ResultFigurePlotData",
                                    None, {"plot_id": iid})
                plot_data = list()
                for data in db_data:
                    data_id, x, y, groupby, plot_type, label, color, marker, linestyle, sort_data, plot_id = data
                    groupby = [g.strip() for g in groupby.split(
                        jube.conf.DEFAULT_SEPARATOR) if g.strip() != ""]
                    result.add_key(x)
                    result.add_key(y)
                    for group in groupby:
                        result.add_key(group)
                    plot_data.append({"x": x, "y": y, "type": plot_type,
                                      "groupby": groupby, "label": label,
                                      "color": color, "marker": marker,
                                      "linestyle": linestyle, "sort": bool(sort_data)})
                result.add_plot(plot_data, legend, xlabel,
                                ylabel, xscale, yscale)
            return result

    @staticmethod
    def _extract_results(etree):
        """Extract all results from etree"""
        results = dict()
        results_order = list()
        valid_tags = ["use", "table", "syslog", "database", "figure"]
        for result_etree in etree.findall("result"):
            result_dir = Parser._get_attr(result_etree, "result_dir")
            if result_dir is not None:
                result_dir = \
                    os.path.expandvars(os.path.expanduser(result_dir))
            sub_results = dict()
            uses = list()
            for element in result_etree:
                Parser._check_tag(element, valid_tags)
                if element.tag == "use":
                    uses.append(Parser._extract_use(element))
                elif element.tag == "table":
                    result = Parser._extract_table(element)
                    result.result_dir = result_dir
                elif element.tag == "syslog":
                    result = Parser._extract_syslog(element)
                elif element.tag == "database":
                    result = Parser._extract_database(element)
                    result.result_dir = result_dir
                elif element.tag == "figure":
                    result = Parser._extract_figure(element)
                    result.result_dir = result_dir
                if element.tag in ["table", "syslog", "database", "figure"]:
                    if result.name in sub_results:
                        raise ValueError(
                            ('Result name "{0}" is used ' +
                             "multiple times").format(result.name))
                    sub_results[result.name] = result
                    if result.name not in results_order:
                        results_order.append(result.name)
            for result in sub_results.values():
                for use in uses:
                    result.add_uses(use)
            if len(set(results.keys()).intersection(
                    set(sub_results.keys()))) > 0:
                raise ValueError(
                    ('Result name(s) "{0}" is/are used ' +
                     "multiple times").format(
                        ",".join(set(results.keys()).intersection(
                            set(sub_results.keys())))))

            results.update(sub_results)
        return results, results_order

    @staticmethod
    def _extract_table(etree_table):
        """Extract a table from etree"""
        name = Parser._attribute_from_element(etree_table, "name")
        separator = \
            Parser._get_attr(etree_table, "separator",
                             jube.conf.DEFAULT_SEPARATOR, False)
        style = Parser._get_attr(etree_table, "style", "csv")
        if style not in ["csv", "pretty", "aligned"]:
            raise ValueError('Not allowed style-type "{0}" '
                             'in <table name="{1}">'.format(style, name))
        sort_names = Parser._get_attr(etree_table, "sort", "").split(
            jube.conf.DEFAULT_SEPARATOR)
        sort_names = [sort_name.strip() for sort_name in sort_names]
        sort_names = [
            sort_name for sort_name in sort_names if len(sort_name) > 0]
        transpose = Parser._get_attr(etree_table, "transpose", "false").lower()
        if transpose not in ["true", "false"]:
            raise ValueError(f'Supported values for <table transpose> of table "{name}": true, false')
        transpose = transpose == "true"
        res_filter = Parser._get_attr(etree_table, "filter")
        table = jube.result_types.table.Table(name, style, separator,
                                              sort_names, transpose,
                                              res_filter)
        for element in etree_table:
            Parser._check_tag(element, ["column"])
            column_name = element.text
            if column_name is None:
                column_name = ""
            column_name = column_name.strip()
            if column_name == "":
                raise ValueError("Empty <column> not allowed")
            colw = Parser._get_attr(element, "colw")
            if colw is not None:
                try:
                    colw = int(colw)
                except ValueError:
                    raise ValueError(f'Supported values for <column colw> of column "{column_name}": integer values')
            title = Parser._get_attr(element, "title")
            format_string = Parser._get_attr(element, "format")
            table.add_column(column_name, colw, format_string, title)
        return table

    @staticmethod
    def _extract_database(etree_database):
        """Extract a database result infos from etree"""
        name = Parser._attribute_from_element(etree_database, "name")
        res_filter = Parser._get_attr(etree_database, "filter")
        primekeys = Parser._get_attr(etree_database, "primekeys", "")
        primekeys = primekeys.replace("[", "").replace("]", "").replace(
            "'", "").split(jube.conf.DEFAULT_SEPARATOR)
        primekeys = [primekey.strip() for primekey in primekeys]
        primekeys = [primekey for primekey in primekeys if len(primekey) > 0]

        if len(primekeys) > 0:
            LOGGER.warning(
                "The `primekeys` attribute of the `<database>`-tag is deprecated. "
                "Instead, use the new `primekey` attribute of the `<key>`-tag. "
                '(<key primekey="true"|"false">..</key>)'
            )

        db_file = Parser._get_attr(etree_database, "file")
        database = jube.result_types.database.Database(
            name, res_filter, primekeys, db_file)
        for element in etree_database:
            Parser._check_tag(element, ["key"])
            key_name = element.text
            if key_name is None:
                key_name = ""
            key_name = key_name.strip()
            if key_name == "":
                raise ValueError("Empty <key> not allowed")
            title = Parser._get_attr(element, "title")
            format_string = Parser._get_attr(element, "format")
            primekey = Parser._get_attr(element, "primekey", "false").lower()
            if primekey not in ["true", "false"]:
                raise ValueError(f'Supported values for <key primekey> of key "{key_name}": true, false')
            primekey = primekey == "true"
            database.add_key(key_name, format_string, title, primekey)
        return database

    @staticmethod
    def _extract_figure(etree_figure):
        """Extract a figure from etree"""
        valid_scale_types = ["linear", "log", "logit", "symlog"]
        valid_plot_types = ["line", "scatter", "bar", "stem", "step"]

        name = Parser._attribute_from_element(etree_figure, "name")
        showfig = Parser._get_attr(etree_figure, "showfig", "true").lower()
        if showfig not in ["true", "false"]:
            raise ValueError(f'Supported values for <figure showfig> of figure "{name}": true, false')
        showfig = showfig == "true"
        savefig = Parser._get_attr(etree_figure, "savefig")
        title = Parser._get_attr(etree_figure, "title", "")
        res_filter = Parser._get_attr(etree_figure, "filter")
        try:
            nrows = int(Parser._get_attr(etree_figure, "nrows", "0"))
        except ValueError:
            raise ValueError(f'Supported values for <figure nrows> of figure "{name}": integer values')
        if nrows < 0:
            nrows = 0
        try:
            ncols = int(Parser._get_attr(etree_figure, "ncols", "0"))
        except ValueError:
            raise ValueError(f'Supported values for <figure ncols> of figure "{name}": integer values')
        if ncols < 0:
            ncols = 0

        figure = jube.result_types.figure.Figure(
            name, showfig, savefig, title, res_filter, nrows, ncols)

        for etree_plot in etree_figure:
            Parser._check_tag(etree_plot, ["plot"])
            legend = Parser._get_attr(etree_plot, "legend", "false").lower()
            if legend not in ["true", "false"]:
                raise ValueError(f'Supported values for <plot legend> of figure "{name}": true, false')
            legend = legend == "true"
            xlabel = Parser._get_attr(etree_plot, "xlabel", "")
            ylabel = Parser._get_attr(etree_plot, "ylabel", "")
            xscale = Parser._get_attr(etree_plot, "xscale", "")
            if xscale not in valid_scale_types and xscale != "":
                raise ValueError(f'Supported values for <plot xscale> of figure "{name}": {", ".join(valid_scale_types)}')
            yscale = Parser._get_attr(etree_plot, "yscale", "")
            if yscale not in valid_scale_types and yscale != "":
                raise ValueError(f'Supported values for <plot yscale> of figure "{name}": {", ".join(valid_scale_types)}')

            plot_data = list()
            for etree_data in etree_plot:
                Parser._check_tag(etree_data, ["data"])
                x = Parser._attribute_from_element(etree_data, "x")
                y = Parser._attribute_from_element(etree_data, "y")
                groupby = Parser._get_attr(etree_data, "groupby", "").split(
                    jube.conf.DEFAULT_SEPARATOR)
                groupby = [g.strip() for g in groupby if g.strip() != ""]
                data_type = Parser._get_attr(etree_data, "type", "line")
                if data_type not in valid_plot_types:
                    raise ValueError(f'Supported values for <data type> of figure "{name}": {", ".join(valid_plot_types)}')
                label = Parser._get_attr(etree_data, "label", "")
                color = Parser._get_attr(etree_data, "color", "")
                marker = Parser._get_attr(etree_data, "marker", "")
                linestyle = Parser._get_attr(etree_data, "linestyle", "")
                sort_data = Parser._get_attr(
                    etree_data, "sort", "false").lower()
                if sort_data not in ["true", "false"]:
                    raise ValueError(f'Supported values for <data sort_data> of figure "{name}": true, false')
                sort_data = sort_data == "true"

                figure.add_key(x)
                figure.add_key(y)
                for group in groupby:
                    figure.add_key(group)
                plot_data.append({"x": x, "y": y, "type": data_type,
                                  "groupby": groupby, "label": label,
                                  "color": color, "marker": marker,
                                  "linestyle": linestyle, "sort": sort_data})
            figure.add_plot(plot_data, legend, xlabel, ylabel, xscale, yscale)
        return figure

    @staticmethod
    def _extract_syslog(etree_syslog):
        """Extract requires syslog information from etree."""
        name = Parser._attribute_from_element(etree_syslog, "name")
        # see if the host, port combination or address is given
        syslog_address = Parser._get_attr(etree_syslog, "address")
        if syslog_address is not None:
            syslog_address = \
                os.path.expandvars(os.path.expanduser(syslog_address))
        syslog_host = Parser._get_attr(etree_syslog, "host")
        syslog_port = Parser._get_attr(etree_syslog, "port")
        if syslog_port is not None:
            try:
                syslog_port = int(syslog_port)
            except ValueError:
                raise ValueError(f'Supported values for <syslog port> of syslog "{name}": integer values')
        syslog_fmt_string = Parser._get_attr(etree_syslog, "format")
        sort_names = Parser._get_attr(etree_syslog, "sort", "").split(
            jube.conf.DEFAULT_SEPARATOR)
        sort_names = [sort_name.strip() for sort_name in sort_names]
        sort_names = [
            sort_name for sort_name in sort_names if len(sort_name) > 0]
        res_filter = Parser._get_attr(etree_syslog, "filter")
        syslog_result = jube.result_types.syslog.SysloggedResult(
            name, syslog_address, syslog_host, syslog_port, syslog_fmt_string,
            sort_names, res_filter)

        for element in etree_syslog:
            Parser._check_tag(element, ["key"])
            key_name = element.text
            if key_name is None:
                key_name = ""
            key_name = key_name.strip()
            if key_name == "":
                raise ValueError("Empty <key> not allowed")
            title = Parser._get_attr(element, "title")
            format_string = Parser._get_attr(element, "format")
            syslog_result.add_key(key_name, format_string, title)
        return syslog_result

    @staticmethod
    def _extract_use(etree_use):
        """Extract a use from etree"""
        if etree_use.text is not None:
            use_names = [use_name.strip() for use_name in
                         etree_use.text.split(jube.conf.DEFAULT_SEPARATOR)]
            return use_names
        else:
            raise ValueError("Empty <use> found")

    def _tree_from_file(self, file_path):
        """Extract a XML tree from a file (doing implicit YAML conversion)"""
        try:
            if file_path.endswith(".xml"):
                return ET.parse(file_path)
            elif file_path.endswith(".yml") or file_path.endswith(".yaml") or \
                jube.util.yaml_converter.\
                    YAML_Converter.is_parseable_yaml_file(file_path):
                include_path = list(self._include_path)
                include_path += Parser._read_envvar_include_path()
                file_handle = jube.util.yaml_converter.YAML_Converter(
                    file_path, include_path, self._tags)
                data = file_handle.read()
                tree = ET.ElementTree(ET.fromstring(data))
                file_handle.close()
                return tree
            else:
                return ET.parse(file_path)
        except Exception:
            LOGGER.error("Error while parsing {0}:".format(file_path))
            raise

    def _extract_extern_set(self, filename, set_type, name, search_name=None, duplicate=None):
        """Load a parameter-/file-/substituteset from a given file"""
        if search_name is None:
            search_name = name
        LOGGER.debug('    Searching for <{0} name="{1}"> in {2}'
                     .format(set_type, search_name, filename))
        file_path = self._find_include_file(filename)
        etree = self._tree_from_file(file_path).getroot()
        Parser._remove_invalid_tags(etree, self._tags)
        self._preprocessor(etree)
        result_set = None

        # Find element in XML-tree
        elements = jube.util.util.get_tree_elements(etree, set_type,
                                                    {"name": search_name})
        # Element can also be the root element itself
        if etree.tag == set_type:
            element = jube.util.util.get_tree_element(
                etree, attribute_dict={"name": search_name})
            if element is not None:
                elements.append(element)

        if elements is not None:
            if len(elements) > 1:
                raise ValueError('"{0}" found multiple times in "{1}"'
                                 .format(search_name, file_path))
            elif len(elements) == 0:
                raise ValueError('"{0}" not found in "{1}"'
                                 .format(search_name, file_path))

            test_duplicate = None
            duplicate_attr = Parser._get_attr(elements[0], "duplicate")
            if duplicate == "###initiated_with_without_duplicate_mentioning###":
                if duplicate_attr is not None:
                    duplicate = duplicate_attr
                else:
                    duplicate = "replace"
            if duplicate != "###initiated_with_without_duplicate_mentioning###" and duplicate is not None:
                if set_type == "parameterset":
                    if duplicate_attr is None:
                        test_duplicate = duplicate
                    else:
                        test_duplicate = duplicate_attr
                if duplicate is not None:
                    if test_duplicate != duplicate:
                        raise ValueError(
                            "The {0} {1} is mentioned at least twice with different duplicate options.".format(set_type, name))
            if duplicate == "###initiated_with_without_duplicate_mentioning###":
                raise Exception("Unknown error in extracting an extern set." +
                                "This should not happen. Please contact the JUBE developers.")

            init_with = Parser._get_attr(elements[0], "init_with")

            # recursive external file open
            if init_with is not None:
                parts = init_with.split(":")
                new_filename = parts[0]
                if len(parts) > 1:
                    new_search_name = parts[1]
                else:
                    new_search_name = search_name
                if (new_filename == filename) and \
                        (new_search_name == search_name):
                    raise ValueError(('Cannot init <{0} name="{1}"> by '
                                      'itself inside "{2}"').format(
                                          set_type, search_name, file_path))
                result_set = self._extract_extern_set(new_filename,
                                                      set_type, name,
                                                      new_search_name, duplicate)

            if set_type == "parameterset":
                if result_set is None:
                    result_set = jube.parameter.Parameterset(name, duplicate)
                for parameter in self._extract_parameters(elements[0]):
                    result_set.add_parameter(parameter)
            elif set_type == "substituteset":
                files, subs = self._extract_subs(elements[0])
                if result_set is None:
                    result_set = \
                        jube.substitute.Substituteset(name, files, subs)
                else:
                    result_set.update_files(files)
                    result_set.update_substitute(subs)
            elif set_type == "fileset":
                if result_set is None:
                    result_set = jube.fileset.Fileset(name)
                files = self._extract_files(elements[0])
                for file_obj in files:
                    if type(file_obj) is not jube.fileset.Prepare:
                        file_obj.file_path_ref = \
                            os.path.join(os.path.dirname(file_path),
                                         file_obj.file_path_ref)
                        if not os.path.isabs(file_obj.file_path_ref):
                            file_obj.file_path_ref = \
                                os.path.relpath(file_obj.file_path_ref,
                                                self.file_path_ref)
                result_set += files
            elif set_type == "patternset":
                if result_set is None:
                    result_set = jube.pattern.Patternset(name)
                for pattern in self._extract_pattern(elements[0]):
                    result_set.add_pattern(pattern)
            return result_set
        else:
            raise ValueError('"{0}" not found in "{1}"'
                             .format(name, file_path))

    def _extract_parametersets_from_database(self, db, benchmark_id):
        """Extract all parametersets from database"""
        parametersets = dict()
        paramsets = db.select("Parameterset", None, {
                              "benchmark_id": benchmark_id})
        for paramset in paramsets:
            name, duplicate, benchmark_id = paramset
            parameterset = jube.parameter.Parameterset(name, duplicate)
            for parameter in self._extract_parameters_from_database(db, name):
                parameterset.add_parameter(parameter)
            parametersets[parameterset.name] = parameterset
        return parametersets

    def _extract_parameters_from_database(self, db, parameterset_name):
        """Extract all parameters from parameterset from database"""
        parameters = list()
        params = db.select("Parameter", None, {
                           "parameterset_name": parameterset_name})
        for param in params:
            iid, name, datatype, export, unit, mode, separator, \
                update_mode, duplicate, value, parameterset_name = param
            export = bool(export)
            parameter = \
                jube.parameter.Parameter.create_parameter(
                    name, value, separator, datatype, None,
                    mode, unit, export, update_mode=update_mode,
                    eval_helper=None, fixed=False, duplicate=duplicate)
            parameters.append(parameter)
        return parameters

    def _extract_parametersets(self, etree):
        """Return parametersets from etree"""

        parametersets = dict()
        for element in etree.findall("parameterset"):
            name = Parser._attribute_from_element(element, "name")
            if name == "":
                raise ValueError('Empty "name" attribute in ' +
                                 "<parameterset> found.")
            LOGGER.debug('  Parsing <parameterset name="{0}">'.format(name))
            duplicate = Parser._get_attr(element, "duplicate", "replace")
            if duplicate not in ["replace", "concat", "error"]:
                raise ValueError('Invalid "duplicate" attribute in ' +
                                 "parameterset {0} found. ".format(name) +
                                 'Use "replace" (default)' +
                                 ', "concat" or "error".')
            init_with = Parser._get_attr(element, "init_with")
            if init_with is not None:
                parts = init_with.split(":")
                if len(parts) > 1:
                    search_name = parts[1]
                else:
                    search_name = None
                if Parser._get_attr(element, "duplicate") is None:
                    duplicate = "###initiated_with_without_duplicate_mentioning###"
                parameterset = self._extract_extern_set(parts[0],
                                                        "parameterset", name,
                                                        search_name, duplicate)
            else:
                parameterset = jube.parameter.Parameterset(name, duplicate)
            for parameter in self._extract_parameters(element):
                parameterset.add_parameter(parameter)
            if parameterset.name in parametersets:
                raise ValueError(
                    '"{0}" not unique'.format(parameterset.name))
            parametersets[parameterset.name] = parameterset
        return parametersets

    @staticmethod
    def _extract_parameters(etree_parameterset):
        """Extract parameters from parameterset

        Return a list of parameters. Parameters might also include lists"""
        parameters = list()
        for param in etree_parameterset:
            Parser._check_tag(param, ["parameter"])
            name = Parser._attribute_from_element(param, "name")
            if name == "":
                raise ValueError(
                    'Empty "name" attribute in <parameter> found.')
            if not re.match(r"^[^\d\W]\w*$", name, re.UNICODE):
                raise ValueError(('name="{0}" in <parameter> ' +
                                  "contains a disallowed " +
                                  "character").format(name))
            separator = Parser._get_attr(
                param, "separator", jube.conf.DEFAULT_SEPARATOR, False)
            parameter_type = Parser._get_attr(param, "type", "string")
            parameter_mode = Parser._get_attr(param, "mode", "text")
            parameter_unit = Parser._get_attr(param, "unit", "")
            parameter_update_mode = Parser._get_attr(param, "update_mode",
                                                     "never")
            if parameter_update_mode not in jube.parameter.UPDATE_MODES:
                raise ValueError(
                    ('update_mode="{0}" in ' +
                     '<parameter name="{1}"> does not exist')
                    .format(parameter_update_mode, name))
            export = Parser._get_attr(param, "export", "false").lower()
            if export not in ["true", "false"]:
                raise ValueError(f'Supported values for <parameter export> of parameter "{name}": true, false')
            export = export == "true"

            duplicate = Parser._get_attr(param, "duplicate", "none")
            if duplicate not in ["replace", "concat", "error", "none"]:
                raise ValueError('Invalid "duplicate" attribute in ' +
                                 "parameter {0} found.".format(name) +
                                 'Use "replace", "concat", ' +
                                 '"error" or "none" (default).')
            if parameter_mode not in jube.conf.ALLOWED_MODETYPES:
                raise ValueError(
                    ('parameter-mode "{0}" not allowed in ' +
                     '<parameter name="{1}">').format(parameter_mode,
                                                      name))
            value_etree = param.find("value")
            if value_etree is not None:
                if value_etree.text is None:
                    value = ""
                else:
                    value = value_etree.text.strip()
            else:
                if param.text is None:
                    value = ""
                else:
                    value = param.text.strip()
            selection_etree = param.find("selection")
            if selection_etree is not None:
                selected_value = selection_etree.text
                if selected_value is None:
                    selected_value = ""
                idx = int(Parser._get_attr(selection_etree, "idx", "-1"))
            else:
                selected_value = Parser._get_attr(param, "selection")
                idx = -1
            if selected_value is not None:
                selected_value = selected_value.strip()
            parameter = \
                jube.parameter.Parameter.create_parameter(
                    name, value, separator, parameter_type, selected_value,
                    parameter_mode, parameter_unit, export, update_mode=parameter_update_mode,
                    idx=idx, eval_helper=None, fixed=False, duplicate=duplicate)
            parameters.append(parameter)
        return parameters

    def _extract_patternsets_from_database(self, db, benchmark_id):
        """Return patternset from database"""
        patternsets = dict()
        pattsets = db.select("Patternset", None, {
                             "benchmark_id": benchmark_id})
        for pattset in pattsets:
            name, benchmark_id = pattset
            patternset = jube.pattern.Patternset(name)
            for pattern in self._extract_pattern_from_database(db, name):
                patternset.add_pattern(pattern)
            patternsets[patternset.name] = patternset
        return patternsets

    def _extract_pattern_from_database(self, db, patternset_name):
        """Extract pattern from patternset from database"""
        patternlist = list()
        patterns = db.select(
            "Pattern", None, {"patternset_name": patternset_name})
        for pattern in patterns:
            name, datatype, unit, mode, dotall, \
                default, value, patternset_name = pattern
            dotall = bool(dotall)
            patternlist.append(jube.pattern.Pattern(name, value, mode,
                                                    datatype, unit,
                                                    default, dotall))
        return patternlist

    def _extract_patternsets(self, etree):
        """Return patternset from etree"""
        patternsets = dict()
        for element in etree.findall("patternset"):
            name = Parser._attribute_from_element(element, "name")
            if name == "":
                raise ValueError('Empty "name" attribute in ' +
                                 "<patternset> found.")
            LOGGER.debug('  Parsing <patternset name="{0}">'.format(name))
            init_with = Parser._get_attr(element, "init_with")
            if init_with is not None:
                parts = init_with.split(":")
                if len(parts) > 1:
                    search_name = parts[1]
                else:
                    search_name = None
                patternset = self._extract_extern_set(parts[0],
                                                      "patternset", name,
                                                      search_name)
            else:
                patternset = jube.pattern.Patternset(name)
            for pattern in Parser._extract_pattern(element):
                patternset.add_pattern(pattern)
            if patternset.name in patternsets:
                raise ValueError('"{0}" not unique'.format(patternset.name))
            patternsets[patternset.name] = patternset
        return patternsets

    @staticmethod
    def _extract_pattern(etree_patternset):
        """Extract pattern from patternset

        Return a list of pattern"""
        patternlist = list()
        for pattern in etree_patternset:
            Parser._check_tag(pattern, ["pattern"])
            name = Parser._attribute_from_element(pattern, "name")
            if name == "":
                raise ValueError(
                    'Empty "name" attribute in <pattern> found.')
            if not re.match(r"^[^\d\W]\w*$", name, re.UNICODE):
                raise ValueError(('name="{0}" in <pattern> ' +
                                  "contains a disallowed " +
                                  "character").format(name))
            pattern_mode = Parser._get_attr(pattern, "mode", "pattern")
            if pattern_mode not in \
                    set(["pattern", "text"]).union(
                        jube.conf.ALLOWED_SCRIPTTYPES):
                raise ValueError(('pattern-mode "{0}" not allowed in ' +
                                  '<pattern name="{1}">').format(
                    pattern_mode, name))
            content_type = Parser._get_attr(pattern, "type", "string")
            unit = Parser._get_attr(pattern, "unit", "")
            dotall = Parser._get_attr(pattern, "dotall", "false").lower()
            if dotall not in ["true", "false"]:
                raise ValueError(f'Supported values for <pattern dotall> of pattern "{name}": true, false')
            dotall = dotall == "true"
            default = Parser._get_attr(pattern, "default")
            if pattern.text is None:
                value = ""
            else:
                value = pattern.text.strip()
            patternlist.append(jube.pattern.Pattern(name, value, pattern_mode,
                                                    content_type, unit,
                                                    default, dotall))
        return patternlist

    def _extract_filesets_from_database(self, db, benchmark_id):
        """Extract filesets from database"""
        filesets = dict()
        sets = db.select("Fileset", None, {"benchmark_id": benchmark_id})
        for fileset in sets:
            name, benchmark_id = fileset
            filesets[name] = jube.fileset.Fileset(name)
            filelist = self._extract_files_from_database(db, name)
            filesets[name] += filelist
        return filesets

    def _extract_files_from_database(self, db, fileset_name):
        """Extract files from database"""
        filelist = list()
        # Extract Copies and Links
        files = db.select("File", None, {"fileset_name": fileset_name})
        for file in files:
            iid, file_type, path, source_dir, name, file_path_ref, \
                active, is_internal_ref, target_dir, fileset_name = file
            is_internal_ref = bool(is_internal_ref)
            active = str(active).lower()
            if file_type == "Copy":
                file_obj = jube.fileset.Copy(path, name, is_internal_ref,
                                             active, source_dir, target_dir)
            elif file_type == "Link":
                file_obj = jube.fileset.Link(path, name, is_internal_ref,
                                             active, source_dir, target_dir)
            file_obj.file_path_ref = file_path_ref
            filelist.append(file_obj)
        # Extract Prepares
        prepares = db.select("Prepare", None, {"fileset_name": fileset_name})
        for prepare in prepares:
            iid, do, stdout_fn, stderr_fn, active, work_dir, fileset_name = prepare
            active = str(active).lower()

            prepare_obj = jube.fileset.Prepare(do, stdout_fn,
                                               stderr_fn, work_dir, active)
            filelist.append(prepare_obj)
        return filelist

    def _extract_filesets(self, etree):
        """Return filesets from etree"""
        filesets = dict()
        for element in etree.findall("fileset"):
            name = Parser._attribute_from_element(element, "name")
            if name == "":
                raise ValueError(
                    'Empty "name" attribute in <fileset> found.')
            LOGGER.debug('  Parsing <fileset name="{0}">'.format(name))
            init_with = Parser._get_attr(element, "init_with")
            filelist = Parser._extract_files(element)
            if name in filesets:
                raise ValueError('"{0}" not unique'.format(name))
            if init_with is not None:
                parts = init_with.split(":")
                if len(parts) > 1:
                    search_name = parts[1]
                else:
                    search_name = None
                filesets[name] = self._extract_extern_set(parts[0],
                                                          "fileset", name,
                                                          search_name)
            else:
                filesets[name] = jube.fileset.Fileset(name)
            filesets[name] += filelist
        return filesets

    @staticmethod
    def _extract_files(etree_fileset):
        """Return filelist from fileset-etree"""
        filelist = list()
        valid_tags = ["copy", "link", "prepare"]
        for etree_file in etree_fileset:
            Parser._check_tag(etree_file, valid_tags)
            if etree_file.tag in ["copy", "link"]:
                separator = Parser._get_attr(etree_file,
                                             "separator", jube.conf.DEFAULT_SEPARATOR, False)
                source_dir = Parser._get_attr(etree_file, "directory", "")
                # New source_dir attribute overwrites deprecated directory
                # attribute
                source_dir_new = Parser._get_attr(etree_file, "source_dir")
                target_dir = Parser._get_attr(etree_file, "target_dir", "")
                if source_dir_new is not None:
                    source_dir = source_dir_new
                active = Parser._get_attr(etree_file, "active", "true")
                file_path_ref = Parser._get_attr(etree_file, "file_path_ref")
                alt_name = Parser._get_attr(etree_file, "name")
                # Check if the filepath is relatively seen to working dir or the
                # position of the xml-input-file
                is_internal_ref = Parser._get_attr(etree_file, "rel_path_ref", "external").lower()
                if is_internal_ref not in ["internal", "external"]:
                    raise ValueError("Supported values for <copy/link rel_path_ref>: external, internal")
                is_internal_ref = is_internal_ref == "internal"
                if etree_file.text is None:
                    raise ValueError("Empty filelist in <{0}> found."
                                     .format(etree_file.tag))
                files = jube.util.util.safe_split(etree_file.text.strip(),
                                                  separator)
                if alt_name is not None:
                    # Use the new alternative filenames
                    names = [name.strip() for name in
                             alt_name.split(jube.conf.DEFAULT_SEPARATOR)]
                    if len(names) != len(files):
                        raise ValueError("Namelist and filelist must have " +
                                         "same length in <{0}>".
                                         format(etree_file.tag))
                else:
                    names = None
                for i, file_path in enumerate(files):
                    path = file_path.strip()
                    if names is not None:
                        name = names[i]
                    else:
                        name = None
                    if etree_file.tag == "copy":
                        file_obj = jube.fileset.Copy(
                            path, name, is_internal_ref, active, source_dir,
                            target_dir)
                    elif etree_file.tag == "link":
                        file_obj = jube.fileset.Link(
                            path, name, is_internal_ref, active, source_dir,
                            target_dir)
                    if file_path_ref is not None:
                        file_obj.file_path_ref = \
                            os.path.expandvars(os.path.expanduser(
                                file_path_ref))
                        
                    filelist.append(file_obj)
            elif etree_file.tag == "prepare":
                cmd = etree_file.text
                if cmd is None:
                    cmd = ""
                cmd = cmd.strip()
                stdout_filename = Parser._get_attr(etree_file, "stdout")
                stderr_filename = Parser._get_attr(etree_file, "stderr")
                alt_work_dir = Parser._get_attr(etree_file, "work_dir")
                active = Parser._get_attr(etree_file, "active", "true")

                prepare_obj = jube.fileset.Prepare(cmd, stdout_filename,
                                                   stderr_filename,
                                                   alt_work_dir, active)
                filelist.append(prepare_obj)
        return filelist

    def _extract_substitutesets_from_database(self, db, benchmark_id):
        """Extract substitutesets from database"""
        substitutesets = dict()
        subsets = db.select("Substituteset", None, {
                            "benchmark_id": benchmark_id})
        for subset in subsets:
            name, benchmark_id = subset
            files, sub_dict = self._extract_subs_from_database(db, name)
            substitutesets[name] = \
                jube.substitute.Substituteset(name, files, sub_dict)
        return substitutesets

    def _extract_subs_from_database(self, db, substituteset_name):
        """Extract substitutes from database"""
        files = list()
        sub_dict = dict()
        file_rows = db.select("Substitutefile", None, {
                              "substituteset_name": substituteset_name})
        for file in file_rows:
            iid, in_file, out_file, out_mode, substituteset_name = file
            files.append((out_file, in_file, out_mode))
        sub_rows = db.select("Substitute", None, {
                             "substituteset_name": substituteset_name})
        for sub in sub_rows:
            iid, source, dest, mode, substituteset_name = sub
            sub_dict[source] = jube.substitute.Sub(source, mode, dest)
        return files, sub_dict

    def _extract_substitutesets(self, etree):
        """Extract substitutesets from benchmark

        Return a dict of substitute sets, e.g.
        {"compilesub": ([iofile0,...], [sub0,...])}"""
        substitutesets = dict()
        for element in etree.findall("substituteset"):
            name = Parser._attribute_from_element(element, "name")
            if name == "":
                raise ValueError('Empty "name" attribute in ' +
                                 "<substituteset> found.")
            LOGGER.debug('  Parsing <substituteset name="{0}">'.format(name))
            init_with = Parser._get_attr(element, "init_with")
            files, subs = Parser._extract_subs(element)
            if name in substitutesets:
                raise ValueError('"{0}" not unique'.format(name))
            if init_with is not None:
                parts = init_with.split(":")
                if len(parts) > 1:
                    search_name = parts[1]
                else:
                    search_name = None
                substitutesets[name] = \
                    self._extract_extern_set(parts[0], "substituteset", name,
                                             search_name)
                substitutesets[name].update_files(files)
                substitutesets[name].update_substitute(subs)
            else:
                substitutesets[name] = \
                    jube.substitute.Substituteset(name, files, subs)
        return substitutesets

    @staticmethod
    def _extract_subs(etree_substituteset):
        """Extract files for substitution and subs from substituteset

        Return a files dict for substitute and a dict of subs
        """
        valid_tags = ["iofile", "sub"]
        files = list()
        subs = dict()
        for sub in etree_substituteset:
            Parser._check_tag(sub, valid_tags)
            if sub.tag == "iofile":
                in_file = Parser._attribute_from_element(sub, "in")
                out_file = Parser._attribute_from_element(sub, "out")
                out_mode = Parser._get_attr(sub, "out_mode", "w")
                if out_mode not in ["w", "a"]:
                    raise ValueError(
                        'out_mode in <iofile> must be "w" or "a"')
                in_file = os.path.expandvars(os.path.expanduser(in_file))
                out_file = os.path.expandvars(os.path.expanduser(out_file))
                files.append((out_file, in_file, out_mode))
            elif sub.tag == "sub":
                source = "" + \
                    Parser._attribute_from_element(sub, "source")
                if source == "":
                    raise ValueError(
                        'Empty "source" attribute in <sub> found.')
                dest = Parser._get_attr(sub, "dest")
                if dest is None:
                    dest = sub.text
                    if dest is None:
                        dest = ""
                    else:
                        dest = dest.strip()
                sub_type = Parser._get_attr(sub, "mode", "text")
                subs[source] = jube.substitute.Sub(source, sub_type, dest)
        return (files, subs)

    @staticmethod
    def _attribute_from_element(element, attribute):
        """Return attribute from element
        element -- etree.Element
        attribute -- string
        Raise a useful exception if value not found """
        value = Parser._get_attr(element, attribute)
        if value is None:
            raise ValueError("Missing attribute '{0}' in <{1}>"
                             .format(attribute, element.tag))
        return value

    @staticmethod
    def _check_tag(element, valid_tags):
        """Check tag and raise a useful exception if needed
        element -- etree.Element
        valid_tags -- list of valid strings
        """
        if element.tag not in valid_tags:
            raise ValueError(("Unknown tag or tag used in wrong " +
                              "position:\n{0}").format(
                jube.util.output.element_tree_tostring(
                    element, encoding="UTF-8")))
