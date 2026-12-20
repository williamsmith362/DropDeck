"""Test the production signer on an inert local bundle. Do not call install or device discovery."""
import os, sys, subprocess, zipfile, plistlib
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
import test_engine as tests
from unittest.mock import patch
e=tests.e
zsign=e.tool("zsign")
t=tests.Worker("test_declared_app_preview")
t.setUpClass()
try:
    t.setUp()
    e.TOOLS["zsign"]=[zsign]
    tests.ssl('req','-x509','-newkey','rsa:2048','-nodes','-days','5','-subj','/CN=Offline fixture root',
        '-keyout',t.d/'root.key','-out',t.d/'root.pem')
    tests.ssl('req','-new','-key',t.key,'-subj','/CN=Offline Test','-out',t.d/'leaf.csr')
    (t.d/'ext').write_text('basicConstraints=critical,CA:FALSE\nkeyUsage=digitalSignature\nextendedKeyUsage=codeSigning\n')
    tests.ssl('x509','-req','-days','2','-in',t.d/'leaf.csr','-CA',t.d/'root.pem','-CAkey',t.d/'root.key','-CAcreateserial','-out',t.crt,'-extfile',t.d/'ext')
    tests.ssl('pkcs12','-export','-in',t.crt,'-inkey',t.key,'-certfile',t.d/'root.pem','-out',t.p12,
        '-passout','stdin',data=(tests.PW+'\n').encode())
    t.der=tests.ssl('x509','-in',t.crt,'-outform','DER')
    t.provision(TeamIdentifier=['LOCALDEMO1'],TeamName='Local Test',Name='Offline unit test',UUID="BE407FE3-9DAD-4A3D-BC3B-62A3659D2C93",ApplicationIdentifierPrefix=['LOCALDEMO1'],Entitlements={'application-identifier':'LOCALDEMO1.example.notch.*','com.apple.developer.team-identifier':'LOCALDEMO1'})
    os.environ['DEVELOPER_DIR']='/Applications/Xcode.app/Contents/Developer'
    tmp=t.d
    (tmp/'main.c').write_text('int main(void) { return 0; }\n')
    subprocess.run(['xcrun','--sdk','iphoneos','clang','-target','arm64-apple-ios16.0','-Wl,-no_adhoc_codesign','-o',tmp/'Offline',tmp/'main.c'],check=True)
    with zipfile.ZipFile(t.app,'w') as z:
        z.writestr('Payload/Offline.app/Info.plist',plistlib.dumps(dict(CFBundleName="Offline",CFBundleDisplayName="Offline",CFBundlePackageType="APPL",CFBundleShortVersionString="1.0",CFBundleVersion="1",CFBundleExecutable="Offline",CFBundleIdentifier="example.notch.offline")))
        z.write(tmp/'Offline','Payload/Offline.app/Offline')
    with patch.object(e,'install',side_effect=AssertionError('No installation permitted')), patch.object(e,'target',side_effect=AssertionError('No device permitted')):
        print('Reviewed', e.execute(dict(action='inspect',ipa=str(t.app))))
        original=t.app.read_bytes()
        request=dict(t.req,action='export',expectedBundle='example.notch.offline')
        del request['device']
        out=Path(e.execute(request)['output'])
        assert out.is_file() and original == t.app.read_bytes()
        print('Real zsign, verified IPA',e.inspect_ipa(out,t.profile.read_bytes()))
        with zipfile.ZipFile(out) as z:
            z.extractall(tmp/'result')
        subprocess.run(['codesign','-dvv',tmp/'result/Payload/Offline.app'],check=True)
        subprocess.run(['codesign','--verify','--strict',tmp/'result/Payload/Offline.app'],check=True)
        art=Path(__file__).resolve().parents[2]/'boringNotch/Assets.xcassets/logo2.imageset/DropDeck.png'
        edits=dict(bundle='example.notch.custom',name='Demo Beta',version='2.5',build='42',icon=str(art))
        result=e.execute(dict(request,edits=edits,destination=tests.A))
        edited=Path(result['output'])
        details=e.execute(dict(action='inspect',ipa=str(edited)))
        assert all(details[k]==edits[k] for k in ('name','bundle','version','build')),details
        assert result['fingerprint']==e.digest_file(edited) and result['profile']['eligible']
        assert original==t.app.read_bytes() and out!=edited and out.exists()
        with zipfile.ZipFile(edited) as z:
            icons=[n for n in z.namelist() if n.startswith('Payload/Offline.app/') and n.lower().endswith('.png')]
            assert icons and all(z.read(n).startswith(b'\x89PNG') for n in icons),icons
            z.extractall(tmp/'edited')
        subprocess.run(['codesign','--verify','--strict',tmp/'edited/Payload/Offline.app'],check=True)
        print('Verified edited app, icon, independent version and build, digest and original preservation.',details,icons)

finally:
    t.tearDown()
    t.tearDownClass()
