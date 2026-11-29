import pytest

from recompt.errors import BuildFailedError, CancelledError, DepsMissingError, StepTimeoutError
from recompt.models import Source, Step
from recompt.runners.container import (
    LATEST_IMAGE,
    CmdResult,
    ContainerRunner,
    Runtime,
    detect_runtime,
    image_for,
    image_tag,
    parse_os_release,
    user_options,
)

# --- image mapping (8.6) ---


LIB = "docker.io/library/"


@pytest.mark.parametrize(
    "release, image, distro, manager, fallback",
    [
        ({"ID": "pop", "VERSION_ID": "24.04", "UBUNTU_CODENAME": "noble"}, "ubuntu:noble", "ubuntu noble", "apt", "ubuntu:latest"),
        ({"ID": "linuxmint", "VERSION_ID": "22", "UBUNTU_CODENAME": "noble"}, "ubuntu:noble", "ubuntu noble", "apt", "ubuntu:latest"),
        ({"ID": "kali", "ID_LIKE": "debian", "DEBIAN_CODENAME": "bookworm"}, "debian:bookworm", "debian bookworm", "apt", "debian:latest"),
        ({"ID": "ubuntu", "VERSION_ID": "22.04"}, "ubuntu:22.04", "ubuntu 22.04", "apt", "ubuntu:latest"),
        ({"ID": "debian", "VERSION_ID": "12"}, "debian:12", "debian 12", "apt", "debian:latest"),
        ({"ID": "fedora", "VERSION_ID": "41"}, "fedora:41", "fedora 41", "dnf", "fedora:latest"),
        ({"ID": "nobara", "ID_LIKE": "rhel centos fedora", "VERSION_ID": "40"}, "fedora:40", "fedora 40", "dnf", "fedora:latest"),
        ({"ID": "arch"}, "archlinux:latest", "arch", "pacman", None),
        ({"ID": "manjaro", "ID_LIKE": "arch"}, "archlinux:latest", "arch", "pacman", None),
    ],
)
def test_known_distros_map_to_image_distro_and_manager(release, image, distro, manager, fallback):
    choice = image_for(release)
    assert choice.image == LIB + image
    assert (choice.distro, choice.manager, choice.matches_host) == (distro, manager, True)
    assert choice.fallback_image == (LIB + fallback if fallback else None)


def test_arch_image_carries_a_no_releases_notice():
    assert "no releases" in image_for({"ID": "arch"}).warning


def test_debian_derivative_without_codename_uses_ubuntu_latest():
    choice = image_for({"ID": "kali", "ID_LIKE": "debian", "VERSION_ID": "2025.1"})
    assert choice.image == LATEST_IMAGE and choice.manager == "apt"
    assert choice.matches_host is False and "may not run" in choice.warning


@pytest.mark.parametrize(
    "release",
    [
        {"ID": "opensuse-tumbleweed", "ID_LIKE": "opensuse suse"},
        {},
        {"ID": "rhel", "ID_LIKE": "fedora", "VERSION_ID": "9.4"},
        {"ID": "centos", "ID_LIKE": "rhel fedora", "VERSION_ID": "9"},
        {"ID": "rocky", "ID_LIKE": "rhel centos fedora", "VERSION_ID": "9.4"},
        {"ID": "almalinux", "ID_LIKE": "rhel centos fedora", "VERSION_ID": "9.4"},
        {"ID": "ol", "ID_LIKE": "fedora", "VERSION_ID": "9.4"},
    ],
)
def test_unknown_distro_falls_back_to_latest_lts_with_warning(release):
    choice = image_for(release)
    assert choice.image == LATEST_IMAGE and choice.fallback_image is None
    assert choice.matches_host is False and "may not run" in choice.warning


def test_parse_os_release():
    text = 'NAME="Pop!_OS"\nID=pop\nVERSION_ID="24.04"\n# comment\nUBUNTU_CODENAME=noble\n'
    assert parse_os_release(text) == {"NAME": "Pop!_OS", "ID": "pop", "VERSION_ID": "24.04", "UBUNTU_CODENAME": "noble"}


# --- runtime detection and user mapping (8.8) ---


def fake_cmd(responses=None):
    calls = []

    def run(args):
        calls.append(args)
        for prefix, result in (responses or {}).items():
            if tuple(args[: len(prefix)]) == prefix:
                return result(args) if callable(result) else result
        return CmdResult(0, "", "")

    run.calls = calls
    return run


def test_podman_preferred_and_rootless_read_from_info():
    run = fake_cmd({("podman", "info"): CmdResult(0, "true\n", "")})
    rt = detect_runtime(which=lambda n: f"/usr/bin/{n}", run_cmd=run, has_subids=lambda: True)
    assert rt == Runtime("podman", rootless=True)


def test_rootless_podman_without_subuid_ranges_is_deps_missing_with_fix():
    run = fake_cmd({("podman", "info"): CmdResult(0, "true\n", "")})
    with pytest.raises(DepsMissingError) as exc:
        detect_runtime(which=lambda n: f"/usr/bin/{n}", run_cmd=run, has_subids=lambda: False)
    assert "usermod --add-subuids" in exc.value.message
    assert "podman system migrate" in exc.value.message


def test_rootful_podman_does_not_need_subuid_ranges():
    run = fake_cmd({("podman", "info"): CmdResult(0, "false\n", "")})
    rt = detect_runtime(which=lambda n: f"/usr/bin/{n}", run_cmd=run, has_subids=lambda: False)
    assert rt == Runtime("podman", rootless=False)


def test_subid_check_reads_both_files(tmp_path):
    from recompt.runners.container import user_has_subids

    uid, gid = tmp_path / "subuid", tmp_path / "subgid"
    uid.write_text("other:100000:65536\nme:165536:65536\n")
    gid.write_text("me:165536:65536\n")
    assert user_has_subids("me", uid, gid) is True
    gid.write_text("other:1:2\n")
    assert user_has_subids("me", uid, gid) is False
    assert user_has_subids("me", tmp_path / "missing", gid) is False


def test_docker_used_when_no_podman_and_rootless_from_security_options():
    run = fake_cmd({("docker", "info"): CmdResult(0, '["name=seccomp","name=rootless"]', "")})
    rt = detect_runtime(which=lambda n: "/usr/bin/docker" if n == "docker" else None, run_cmd=run)
    assert rt == Runtime("docker", rootless=True)


def test_no_runtime_is_deps_missing():
    with pytest.raises(DepsMissingError) as exc:
        detect_runtime(which=lambda n: None, run_cmd=fake_cmd())
    assert "--host-build" in exc.value.message


@pytest.mark.parametrize(
    "rt, start, build",
    [
        (Runtime("podman", True), ["--userns=keep-id"], []),
        (Runtime("podman", False), [], ["--user", "1000:1001"]),
        (Runtime("docker", False), [], ["--user", "1000:1001"]),
        (Runtime("docker", True), [], []),
    ],
)
def test_user_options_per_runtime_mode(rt, start, build):
    opts = user_options(rt, 1000, 1001)
    assert (opts.start, opts.build, opts.root) == (start, build, ["--user", "0:0"])


# --- lifecycle (8.10) ---


def make_runner(rt=Runtime("docker", False), run_cmd=None, run_process=None, image="docker.io/library/ubuntu:noble",
                fallback_image="docker.io/library/ubuntu:latest"):
    processes = []

    def default_process(argv, **kw):
        processes.append(argv)
        return 0

    r = ContainerRunner(
        workdir="/home/me/proj",
        runtime=rt,
        image=image,
        fallback_image=fallback_image,
        timeout=30,
        on_output=lambda _: None,
        run_id="abc123",
        uid=1000,
        gid=1001,
        run_cmd=run_cmd or fake_cmd(),
        run_process=run_process or default_process,
    )
    return r, processes


def step(command, kind="build", shell="exec", cwd=".", as_root=False):
    return Step(kind=kind, command=command, shell=shell, cwd=cwd, as_root=as_root, source=Source.BUILD_FILE)


def test_start_command_and_base_setup():
    run = fake_cmd()
    r, processes = make_runner(run_cmd=run)
    r.start()
    assert run.calls[0] == ["docker", "image", "inspect", "docker.io/library/ubuntu:noble"]
    [start] = [c for c in run.calls if c[:2] == ["docker", "run"]]
    for flag in ("-d", "--rm", "--init"):
        assert flag in start
    assert start[start.index("--name") + 1] == "recompt-abc123"
    assert start[start.index("--label") + 1] == "recompt=1"
    sec = [start[i + 1] for i, a in enumerate(start) if a == "--security-opt"]
    assert sec == ["no-new-privileges", "label=disable"]
    mounts = [start[i + 1] for i, a in enumerate(start) if a == "-v"]
    assert mounts == ["/home/me/proj:/src"]
    assert start[-3:] == ["docker.io/library/ubuntu:noble", "sleep", "infinity"]

    [setup] = processes
    assert setup[:2] == ["docker", "exec"]
    assert setup[setup.index("--user") + 1] == "0:0"
    script = setup[-1]
    assert "ca-certificates" in script and "build-essential" in script
    assert "safe.directory" in script and "/opt/recompt/home" in script


def missing_images(*absent):
    def result(args):
        return CmdResult(125, "", "manifest unknown") if args[-1] in absent else CmdResult(0, "", "")

    return result


def test_present_image_is_not_pulled():
    run = fake_cmd()
    r, _ = make_runner(run_cmd=run)
    r.start()
    assert not any(c[:2] == ["docker", "pull"] for c in run.calls)


def test_missing_image_is_pulled():
    run = fake_cmd({("docker", "image", "inspect"): missing_images(LIB + "ubuntu:noble")})
    r, _ = make_runner(run_cmd=run)
    r.start()
    assert ["docker", "pull", LIB + "ubuntu:noble"] in run.calls
    [start] = [c for c in run.calls if c[:2] == ["docker", "run"]]
    assert start[-3] == LIB + "ubuntu:noble"


def test_failed_pull_falls_back_within_the_family_and_warns():
    absent = missing_images(LIB + "fedora:99")
    run = fake_cmd({("docker", "image", "inspect"): absent, ("docker", "pull"): absent})
    r, _ = make_runner(run_cmd=run, image=LIB + "fedora:99", fallback_image=LIB + "fedora:latest")
    r.start()
    [start] = [c for c in run.calls if c[:2] == ["docker", "run"]]
    assert start[-3] == LIB + "fedora:latest"
    assert any("fedora:99" in w and "fedora:latest" in w for w in r.warnings)


def test_failed_pull_without_fallback_is_deps_missing():
    absent = missing_images(LIB + "archlinux:latest")
    run = fake_cmd({("docker", "image", "inspect"): absent, ("docker", "pull"): absent})
    r, _ = make_runner(run_cmd=run, image=LIB + "archlinux:latest", fallback_image=None)
    with pytest.raises(DepsMissingError) as exc:
        r.start()
    assert "archlinux:latest" in exc.value.message
    assert not any(c[:2] == ["docker", "run"] for c in run.calls)


def test_failed_pull_of_fallback_too_is_deps_missing():
    absent = missing_images(LIB + "fedora:99", LIB + "fedora:latest")
    run = fake_cmd({("docker", "image", "inspect"): absent, ("docker", "pull"): absent})
    r, _ = make_runner(run_cmd=run, image=LIB + "fedora:99", fallback_image=LIB + "fedora:latest")
    with pytest.raises(DepsMissingError) as exc:
        r.start()
    assert "fedora:99" in exc.value.message and "fedora:latest" in exc.value.message
    assert exc.value.message.count("manifest unknown") == 2


def test_container_that_cannot_start_is_build_failure():
    run = fake_cmd({("docker", "run"): CmdResult(125, "", "boom")})
    r, _ = make_runner(run_cmd=run)
    with pytest.raises(BuildFailedError):
        r.start()


def env_of(argv):
    return {argv[i + 1].split("=", 1)[0]: argv[i + 1].split("=", 1)[1] for i, a in enumerate(argv) if a == "-e"}


def test_build_step_exec_user_env_and_workdir():
    r, processes = make_runner()
    r.run(step(["cargo", "build"], cwd="crates/x"))
    argv = processes[-1]
    assert argv[argv.index("--user") + 1] == "1000:1001"
    assert argv[argv.index("-w") + 1] == "/src/crates/x"
    env = env_of(argv)
    assert env["HOME"] == "/opt/recompt/home"
    assert env["CARGO_HOME"] == "/opt/recompt/cargo" and env["RUSTUP_HOME"] == "/opt/recompt/rustup"
    assert env["GOPATH"] == "/opt/recompt/gopath"
    assert env["npm_config_cache"].startswith("/opt/recompt") and env["PIP_CACHE_DIR"].startswith("/opt/recompt")
    assert env["PATH"].startswith("/opt/recompt/tools/bin:/opt/recompt/cargo/bin:")
    assert argv[-2:] == ["cargo", "build"]
    assert argv[argv.index("recompt-abc123") + 1 :] == ["cargo", "build"]


def test_rootless_podman_build_step_has_no_user_flag():
    r, processes = make_runner(rt=Runtime("podman", True))
    r.run(step("make", shell="sh"))
    assert "--user" not in processes[-1]
    assert processes[-1][-3:] == ["sh", "-c", "make"]


def test_install_step_runs_as_root_in_slash_and_fixes_permissions():
    r, processes = make_runner()
    r.run(step("apt-get install -y cmake", kind="install", shell="sh", cwd="/", as_root=True))
    argv = processes[-1]
    assert argv[argv.index("--user") + 1] == "0:0"
    assert argv[argv.index("-w") + 1] == "/"
    assert argv[-1].startswith("apt-get install -y cmake")
    assert argv[-1].endswith("chmod -R a+rwX /opt/recompt")


def test_windows_shells_are_rejected_in_container():
    r, _ = make_runner()
    with pytest.raises(BuildFailedError):
        r.run(step("dir", shell="cmd"))


def test_timeout_removes_container_then_raises():
    def slow(argv, **kw):
        raise StepTimeoutError("too slow")

    run = fake_cmd()
    r, _ = make_runner(run_cmd=run, run_process=slow)
    with pytest.raises(StepTimeoutError):
        r.run(step(["make"]))
    assert ["docker", "rm", "-f", "recompt-abc123"] in run.calls


def test_stop_removes_container():
    run = fake_cmd()
    r, _ = make_runner(run_cmd=run)
    r.stop()
    assert run.calls[-1] == ["docker", "rm", "-f", "recompt-abc123"]


# --- interpreted image (8.12) ---


def test_image_tag_is_stable_lowercase_hex():
    tag = image_tag("https://github.com/o/r", "main")
    assert tag == image_tag("https://github.com/o/r", "main")
    assert tag != image_tag("https://github.com/o/r", "dev")
    prefix, digest = tag.split("/")
    assert prefix == "recompt" and len(digest) == 12 and digest == digest.lower()


def test_commit_and_launch_command():
    run = fake_cmd()
    r, _ = make_runner(run_cmd=run)
    tag = r.commit("https://github.com/o/r", "main")
    assert run.calls[-1] == ["docker", "commit", "recompt-abc123", tag]
    cmd = r.launch_command(tag, ["npm", "start"])
    assert cmd[:4] == ["docker", "run", "--rm", "-it"]
    assert cmd[cmd.index("--user") + 1] == "1000:1001"
    assert [cmd[i + 1] for i, a in enumerate(cmd) if a == "-v"] == ["/home/me/proj:/src"]
    assert cmd[cmd.index("-w") + 1] == "/src"
    assert env_of(cmd)["HOME"] == "/opt/recompt/home"
    assert cmd[-3:] == [tag, "npm", "start"]
    assert "sleep" not in cmd


def capturing_runner(code=0, out=(), err=(), raises=None, **kw):
    calls, seen, commands = [], [], []

    def process(argv, *, on_output, on_error=None, timeout, **rest):
        calls.append({"argv": argv, "timeout": timeout, **rest})
        if raises:
            raise raises
        for line in out:
            on_output(line)
        for line in err:
            (on_error or on_output)(line)
        return code

    run = fake_cmd()
    r = ContainerRunner(workdir="/home/me/proj", runtime=Runtime("docker", False), image="i", timeout=30,
                        on_output=seen.append, run_id="abc123", uid=1000, gid=1001, run_cmd=run,
                        run_process=process, log_command=commands.append, **kw)
    return r, calls, seen, commands, run


def test_capture_runs_as_build_user_and_returns_full_stdout_and_stderr_apart():
    lines = [f"line {i}" for i in range(100)]
    r, calls, seen, _, _ = capturing_runner(out=lines, err=["warning: x"])
    got = r.capture(["readelf", "-d", "/src/bin/app"])
    argv = calls[0]["argv"]
    assert argv[:2] == ["docker", "exec"]
    assert argv[argv.index("--user") + 1] == "1000:1001"
    assert argv[argv.index("-w") + 1] == "/src"
    assert argv[-4:] == ["recompt-abc123", "readelf", "-d", "/src/bin/app"]
    assert got.returncode == 0 and got.stdout == "\n".join(lines) + "\n" and got.stderr == "warning: x\n"
    assert calls[0]["timeout"] == 120
    assert seen == []


def test_capture_as_root_runs_in_the_root_folder():
    r, calls, *_ = capturing_runner()
    r.capture(["pacman", "-Fy"], root=True, timeout=600)
    argv = calls[0]["argv"]
    assert argv[argv.index("--user") + 1] == "0:0" and argv[argv.index("-w") + 1] == "/"
    assert calls[0]["timeout"] == 600


@pytest.mark.parametrize("error", [StepTimeoutError("slow"), CancelledError("stop")])
def test_capture_timeout_or_ctrl_c_removes_the_container(error):
    r, _, _, _, run = capturing_runner(raises=error)
    with pytest.raises(type(error)):
        r.capture(["apt-file", "update"], root=True)
    assert ["docker", "rm", "-f", "recompt-abc123"] in run.calls


def test_capture_can_stream_after_a_notice():
    r, _, seen, _, _ = capturing_runner(out=["Get:1 ...", "Get:2 ..."])
    got = r.capture(["apt-file", "update"], root=True, stream=True, notice="Downloading the apt file index (about 410 MB)")
    assert seen == ["Downloading the apt file index (about 410 MB)", "Get:1 ...", "Get:2 ..."]
    assert "Get:2" in got.stdout


def test_every_capture_command_is_logged():
    r, _, _, commands, _ = capturing_runner()
    r.capture(["dpkg-query", "-S", "/usr/include/a b.h"])
    assert commands == ["dpkg-query -S '/usr/include/a b.h'"]
