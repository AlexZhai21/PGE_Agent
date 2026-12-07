from setuptools import find_packages, setup

# Group 3 uses regular packages under src. Group 2 has a separately mapped root.
group3_packages = find_packages(where="src", include=["pge_agent", "pge_agent.*"])
setup(packages=[*group3_packages, "group2_forecasting"])
