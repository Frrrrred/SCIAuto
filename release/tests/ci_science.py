"""Partition integration tests by their actual need for a local Linux Docker engine."""
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
DOCKER_METHODS = {
    "workbench.test_r21_s4_scientific_engines": "test_05_cli_adapter_factory_trajectory_bench_hypothesis_tree_and_4way_memory",
    "workbench.tests.test_r18_evolution_and_metabolism": "test_03_trajectory_to_benchmark_verifier_and_oracle_self_check",
    "workbench.tests.test_r19_frontend_rpc": "test_03_evolution_micro_skills_hypothesis_doc_rot_and_benchmark_rpc",
    "workbench.tests.test_r22_s1_engine_reachability": "test_05_five_new_agent_tools_execute_through_real_dispatch",
}


def cases(suite):
    for case in suite:
        if isinstance(case, unittest.TestSuite):
            yield from cases(case)
        else:
            yield case


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("partition", choices=["portable", "docker"])
    use_docker = parser.parse_args().partition == "docker"
    selected = unittest.TestSuite()
    for module, docker_method in DOCKER_METHODS.items():
        found = list(cases(unittest.defaultTestLoader.loadTestsFromName(module)))
        if sum(test.id().endswith("." + docker_method) for test in found) != 1:
            raise ValueError("Missing Docker integration test in " + module)
        selected.addTests(test for test in found if test.id().endswith("." + docker_method) == use_docker)
    sys.exit(not unittest.TextTestRunner(verbosity=2).run(selected).wasSuccessful())
