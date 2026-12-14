import os
from io import StringIO

from conan import ConanFile
from conan.errors import ConanException
from conan.tools.build import can_run
from conan.tools.cmake import CMake, cmake_layout


class TestPackageConan(ConanFile):
    settings = "os", "arch", "compiler", "build_type"
    generators = "CMakeToolchain", "CMakeDeps", "VirtualRunEnv"
    test_type = "explicit"

    def layout(self):
        cmake_layout(self)

    def requirements(self):
        self.requires(self.tested_reference_str)

    def build(self):
        cmake = CMake(self)
        cmake.configure()
        cmake.build()

    def test(self):
        if can_run(self):
            # The toolchain itself, by its package path: a lean/lake found on
            # PATH (an elan proxy, say) would not test this package.
            bindir = self.dependencies["lean4"].cpp_info.bindirs[0]
            for tool in ("lean", "lake"):
                self.run(f'"{os.path.join(bindir, tool)}" --version', env="conanrun")
            bin_path = os.path.join(self.cpp.build.bindirs[0], "test_package")
            self.run(bin_path, env="conanrun")
            self._check_linker_flags(bindir)
            self._link_lean_program(bindir)

    def _check_linker_flags(self, bindir):
        # Lean compiles these flags into its runtime. A path outside the package is a path of
        # the machine that built it, which a user of the binary does not have.
        root = os.path.realpath(self.dependencies["lean4"].package_folder)
        flags = StringIO()
        self.run(f'"{os.path.join(bindir, "leanc")}" --print-ldflags', stdout=flags, env="conanrun")
        for flag in flags.getvalue().split():
            path = flag.removeprefix("-L")
            if os.path.isabs(path) and os.path.commonpath([root, os.path.realpath(path)]) != root:
                raise ConanException(f"lean4 linker flag names a path outside the package: {flag}")

    def _link_lean_program(self, bindir):
        # leanc links with the flags above, as lake does for every Lean program.
        c_file = os.path.join(self.build_folder, "lean_program.c")
        program = os.path.join(self.build_folder, "lean_program")
        # lean only reads a file below its working directory.
        lean = os.path.join(bindir, "lean")
        self.run(f'"{lean}" -c "{c_file}" Main.lean', cwd=self.source_folder, env="conanrun")
        self.run(f'"{os.path.join(bindir, "leanc")}" -o "{program}" "{c_file}"', env="conanrun")
        self.run(f'"{program}"', env="conanrun")
