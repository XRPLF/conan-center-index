import os
import shutil
from io import StringIO

from conan import ConanFile
from conan.errors import ConanException, ConanInvalidConfiguration
from conan.tools.cmake import CMake, CMakeToolchain, cmake_layout
from conan.tools.files import copy, replace_in_file
from conan.tools.gnu import PkgConfigDeps
from conan.tools.scm import Git

# 2.7: PkgConfigDeps.set_property.
required_conan_version = ">=2.7.0"


class Lean4Conan(ConanFile):
    """The Lean 4 toolchain (lean, lake, leanc, headers, runtime), built from
    the release commit so that its githash, which lake keys its traces on,
    matches mathlib's olean cache.

    Building needs git and network access (cadical, mimalloc, leantar)."""

    name = "lean4"
    description = "The Lean 4 theorem prover and toolchain"
    license = "Apache-2.0"
    url = "https://github.com/XRPLF/conan-center-index"
    homepage = "https://github.com/leanprover/lean4"
    topics = ("lean", "lean4", "theorem-prover", "formal-verification")

    settings = "os", "arch", "compiler", "build_type"

    # The libraries that every Lean program links, by dependency.
    _bundled_libs = {"gmp": ["gmp"], "libuv": ["uv"], "openssl": ["ssl", "crypto"]}

    def layout(self):
        cmake_layout(self, src_folder="src")

    def validate(self):
        if self.settings.compiler == "msvc":
            raise ConanInvalidConfiguration(f"{self.ref}: MSVC is not supported")
        # The package carries their static libraries, see build().
        for name in self._bundled_libs:
            if self.dependencies[name].options.get_safe("shared"):
                raise ConanInvalidConfiguration(f"{self.ref}: {name} must be a static library")

    def requirements(self):
        self.requires("gmp/6.3.0")
        self.requires("libuv/1.53.0")
        self.requires("openssl/[>=3 <4]")

    def build_requirements(self):
        self.tool_requires("cmake/[>=3.21 <5]")
        self.tool_requires("pkgconf/2.2.0")

    def source(self):
        source = self.conan_data["sources"][self.version]
        Git(self).fetch_commit(source["url"], source["commit"])
        # Lean compiles these linker flags into its runtime, and lake links every program with
        # them. Name the libraries, as the paths are in the Conan cache of the builder.
        cmakelists = os.path.join(self.source_folder, "src", "CMakeLists.txt")
        append = "string(APPEND LEAN_EXTRA_LINKER_FLAGS"
        replace_in_file(self, cmakelists, f'{append} " ${{GMP_LIBRARIES}}")', f'{append} " -lgmp")')
        replace_in_file(self, cmakelists, f'{append} " ${{OPENSSL_LIBRARIES_STR}}")', f'{append} " -lssl -lcrypto")')
        # libuv's flags are from pkg-config: keep its system libraries.
        join = 'string(JOIN " " LIBUV_LDFLAGS ${LIBUV_LDFLAGS})'
        replace_in_file(self, cmakelists, join, f'list(FILTER LIBUV_LDFLAGS EXCLUDE REGEX "^-L")\n  {join}')

    def generate(self):
        # Lean only builds with Makefiles, and configures its two stages as
        # sub-builds that do not get Conan's toolchain file: pass its path.
        tc = CMakeToolchain(self, generator="Unix Makefiles")
        toolchain = os.path.join(self.generators_folder, "conan_toolchain.cmake")
        tc.cache_variables["STAGE0_CMAKE_TOOLCHAIN_FILE"] = toolchain
        tc.cache_variables["STAGE1_CMAKE_TOOLCHAIN_FILE"] = toolchain
        # Installed at the root, `LICENSES` (a file) would collide with
        # `licenses/` on a case-insensitive filesystem; package() copies them.
        tc.cache_variables["INSTALL_LICENSE"] = False
        # Use the pinned cadical and leantar, not whatever is on PATH (the Nix
        # shell's lean4 has an older leantar that cannot read mathlib's cache).
        tc.cache_variables["CADICAL"] = False
        tc.cache_variables["LEANTAR"] = False

        compilers = self.conf.get("tools.build:compiler_executables", default={}, check_type=dict)
        tc.cache_variables["LEANC_CC"] = compilers.get("c", "cc")

        # By default, the binaries embed the builder's path for the compiler and libstdc++.
        # If the dev flake does not have the exact same paths, the binaries won't run.
        # Link libstdc++ statically on Linux (macOS's libc++ is a stable system library).
        if self.settings.os == "Linux" and str(self.settings.compiler.libcxx).startswith("libstdc++"):
            # The Lean libraries, linked by the C compiler. --exclude-libs keeps the
            # copy private, as libleanshared shares the process with the consumer's own libstdc++.
            tc.cache_variables["LEAN_CXX_STDLIB"] = (
                "-static-libstdc++ -Wl,-Bstatic -lstdc++ -Wl,-Bdynamic -Wl,--exclude-libs,libstdc++.a"
            )
            # The lean and lake executables.
            tc.cache_variables["LEANC_INTERNAL_LINKER_FLAGS"] = "-static-libstdc++"
            # The cadical executable (lean feature: bv_decide): its makefile otherwise links
            # with `c++` and ignores the flags above.
            tc.cache_variables["CADICAL_USE_CUSTOM_CXX"] = True
        tc.generate()
        # Lean finds gmp, libuv and openssl through pkg-config, by those names.
        deps = PkgConfigDeps(self)
        deps.set_property("libuv", "pkg_config_name", "libuv")
        deps.generate()

    def build(self):
        # lib/lean is the only folder that leanc and lake always search, and Lean installs all of
        # it. The copies make the package independent of where its dependencies are.
        libdir = os.path.join(self.build_folder, "stage1", "lib", "lean")
        for name, libs in self._bundled_libs.items():
            for lib in libs:
                copy(self, f"lib{lib}.a", src=self.dependencies[name].cpp_info.libdir, dst=libdir)
        cmake = CMake(self)
        cmake.configure()
        cmake.build()
        # Without git at configure time Lean silently embeds an empty githash.
        expected = self.conan_data["sources"][self.version]["commit"]
        githash = StringIO()
        self.run(f'"{os.path.join(self.build_folder, "stage1", "bin", "lean")}" --githash', stdout=githash)
        if githash.getvalue().strip() != expected:
            raise ConanException(f"{self.ref}: built githash {githash.getvalue().strip()!r}, expected {expected}")

    def package(self):
        CMake(self).install()
        licenses = os.path.join(self.package_folder, "licenses")
        os.makedirs(licenses)
        for name in ("LICENSE", "LICENSES"):
            shutil.copy(os.path.join(self.source_folder, name), licenses)

    def package_info(self):
        self.cpp_info.libdirs = [os.path.join("lib", "lean")]
        # Lake before the runtime it depends on.
        self.cpp_info.libs = ["Lake", "leanshared"]
