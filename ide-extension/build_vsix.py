#!/usr/bin/env python3
"""Build a valid .vsix archive for welet-chao.agy-nested-sessions without npm tools."""

from __future__ import annotations

import json
import os
import zipfile

EXT_DIR = os.path.dirname(os.path.abspath(__file__))
with open(os.path.join(EXT_DIR, "package.json"), "r", encoding="utf-8") as f:
    PKG = json.load(f)

PUBLISHER = PKG["publisher"]
NAME = PKG["name"]
VERSION = PKG["version"]
DISPLAY = PKG["displayName"]
DESC = PKG["description"]
OUT_VSIX = os.path.join(EXT_DIR, f"{PUBLISHER}.{NAME}-{VERSION}.vsix")

CONTENT_TYPES_XML = """<?xml version="1.0" encoding="utf-8"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
  <Default Extension=".json" ContentType="application/json"/>
  <Default Extension=".js" ContentType="application/javascript"/>
  <Default Extension=".md" ContentType="text/markdown"/>
  <Default Extension=".svg" ContentType="image/svg+xml"/>
  <Default Extension=".vsixmanifest" ContentType="text/xml"/>
</Types>
"""

VSIX_MANIFEST = f"""<?xml version="1.0" encoding="utf-8"?>
<PackageManifest Version="2.0.0" xmlns="http://schemas.microsoft.com/developer/vsx-schema/2011" xmlns:d="http://schemas.microsoft.com/developer/vsx-schema-design/2011">
  <Metadata>
    <Identity Language="en-US" Id="{NAME}" Version="{VERSION}" Publisher="{PUBLISHER}"/>
    <DisplayName>{DISPLAY}</DisplayName>
    <Description xml:space="preserve">{DESC}</Description>
    <Properties>
      <Property Id="Microsoft.VisualStudio.Code.Engine" Value="{PKG['engines']['vscode']}" />
      <Property Id="Microsoft.VisualStudio.Code.ExtensionDependencies" Value="" />
      <Property Id="Microsoft.VisualStudio.Code.ExtensionPack" Value="" />
      <Property Id="Microsoft.VisualStudio.Code.ExtensionKind" Value="workspace" />
    </Properties>
  </Metadata>
  <Installation>
    <InstallationTarget Id="Microsoft.VisualStudio.Code" Version="{PKG['engines']['vscode']}"/>
  </Installation>
  <Dependencies/>
  <Assets>
    <Asset Type="Microsoft.VisualStudio.Code.Manifest" d:Source="File" Path="extension/package.json" Addressable="true"/>
    <Asset Type="Microsoft.VisualStudio.Services.Content.Details" d:Source="File" Path="extension/README.md" Addressable="true"/>
  </Assets>
</PackageManifest>
"""


def main() -> None:
    files = ("package.json", "extension.js", "README.md", "media/icon.svg")
    with zipfile.ZipFile(OUT_VSIX, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", CONTENT_TYPES_XML)
        zf.writestr("extension.vsixmanifest", VSIX_MANIFEST)
        for rel in files:
            zf.write(os.path.join(EXT_DIR, rel), arcname=f"extension/{rel}")
    print(f"Built {OUT_VSIX}")


if __name__ == "__main__":
    main()
