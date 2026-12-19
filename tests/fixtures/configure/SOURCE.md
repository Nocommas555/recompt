# Recorded configure logs

Recorded 2026-12-01 in `docker.io/library/ubuntu:noble` with the distribution's
CMake 3.28.3, Meson 1.3.2, GNU Autoconf 2.71 and pkgconf 1.8.1. Each log is the
full output of a configure step that failed on a missing system package:

| Log | Project | Missing |
|---|---|---|
| `dolphin_libudev.log` | `find_package(LIBUDEV REQUIRED)` with Dolphin's own `CMake/FindLIBUDEV.cmake` (copied in `projects/`) | libudev |
| `cmake_config.log` | `find_package(Qt6 REQUIRED COMPONENTS Charts)` | Qt6 config file |
| `cmake_zlib.log` | `find_package(ZLIB REQUIRED)` (CMake's own FindZLIB) | zlib |
| `cmake_pkgconfig.log` | `pkg_check_modules(SDL2 REQUIRED sdl2>=2.0)` | sdl2 `.pc` |
| `meson_dep.log` | `dependency('libudev')` | libudev `.pc` |
| `autotools_pkg.log` | `PKG_CHECK_MODULES([UDEV], [libudev])` | libudev `.pc` |
| `autotools_header.log` | `AC_CHECK_HEADER([zlib.h], [], [AC_MSG_ERROR(...)])` | zlib.h |
| `cmake_pkgconfig_tool.log` | `find_package(PkgConfig REQUIRED)`; recorded 2026-12-04 by a live recompt run (CMake 4.5 from pip) | pkg-config program |
| `dolphin_pkgconfig_target.log` | Dolphin's generate step: `target_link_libraries(... PkgConfig::XRANDR)` after an optional `pkg_check_modules(XRANDR xrandr IMPORTED_TARGET)` that found nothing; recorded 2026-12-19 by a live recompt run (CMake 4.5 from pip), output shortened to the error | xrandr `.pc` |
| `dolphin_libevdev_no_pkgconfig.log` | Dolphin's configure with `libevdev-dev` installed but no pkg-config: optional `find_package(PkgConfig)`, then `FindLIBEVDEV.cmake` fails; recorded 2026-12-19 by a live recompt run (CMake 4.5 from pip) | pkg-config program |
