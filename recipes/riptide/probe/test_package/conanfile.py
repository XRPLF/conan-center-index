from conan import ConanFile


class RiptideProbeTestConan(ConanFile):
    def test(self):
        self.output.info("riptide probe package ok")
