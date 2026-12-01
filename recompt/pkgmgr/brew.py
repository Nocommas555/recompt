from recompt.models import InstallProposal, ProposedPackage, Requirement
from recompt.pkgmgr.toolchains import RUSTUP, TOOLCHAINS, install_step


def propose(requirements: list[Requirement]) -> list[InstallProposal]:
    packages: list[ProposedPackage] = []
    report: list[ProposedPackage] = []
    extra: list[InstallProposal] = []

    for req in requirements:
        info = TOOLCHAINS.get(req.tool)
        if info and info.installer == "rustup":
            if not any(p.manager == "rustup" for p in extra):
                extra.append(
                    InstallProposal(
                        manager="rustup", packages=[ProposedPackage.of("rustup", req)],
                        commands=[install_step(RUSTUP, as_root=False, shell="sh")],
                    )
                )
        elif info and info.installer == "npm":
            extra.append(
                InstallProposal(
                    manager="npm", packages=[ProposedPackage.of(req.tool, req)],
                    commands=[install_step(["npm", "install", "-g", req.tool], as_root=False)],
                )
            )
        elif info and info.brew:
            if info.brew not in [p.name for p in packages]:
                packages.append(ProposedPackage.of(info.brew, req))
        else:
            report.append(ProposedPackage.of(req.tool, req))

    proposals = []
    if packages:
        names = [p.name for p in packages]
        proposals.append(
            InstallProposal(manager="brew", packages=packages, commands=[install_step(["brew", "install", *names], as_root=False)])
        )
    if report:
        proposals.append(InstallProposal(manager="report-only", packages=report))
    return proposals + extra
