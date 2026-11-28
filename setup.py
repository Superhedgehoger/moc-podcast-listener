"""Ship the compatible script entry points and their colocated references."""
from pathlib import Path
from shutil import rmtree

from setuptools import setup
from setuptools.command.build_py import build_py


class BuildWithLegacyScripts(build_py):
    def run(self):
        # Setuptools reuses build_lib between wheel builds. Refresh this package
        # so a deleted backend or skill cannot survive in the next wheel.
        package = Path(self.build_lib) / "moc_podcast"
        if package.exists():
            rmtree(package)
        super().run()
        root = Path(__file__).resolve().parent
        destination = package / "_legacy"
        files = [
            *root.glob("*.py"), *root.glob("*.sh"),
            *(root / "references").glob("*.md"),
            *(root / "scripts").glob("*.py"), *(root / "skills").glob("*/SKILL.md"),
        ]
        for source in files:
            if source.name not in {"setup.py", "check_release.py"}:
                target = destination / source.relative_to(root)
                self.mkpath(str(target.parent))
                self.copy_file(str(source), str(target))


setup(cmdclass={"build_py": BuildWithLegacyScripts})
