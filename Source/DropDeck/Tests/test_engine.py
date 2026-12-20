import datetime as dt
import base64
import json
import os
import plistlib
import secrets
import shutil
import subprocess as sp
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'Resources'))
import engine as e

A = '00000000-' + 'A' * 16
B = '00000000-' + 'B' * 16
PW = secrets.token_hex(12) + " ' $mixed; /&"
SSL = shutil.which('openssl')


def ipa(path, id='com.example.sample'):
    with zipfile.ZipFile(path, 'w') as z:
        z.writestr('Payload/Sample.app/Info.plist', plistlib.dumps(
            dict(CFBundleIdentifier=id, CFBundleExecutable='Sample'), fmt=plistlib.FMT_BINARY))
        z.writestr('Payload/Sample.app/Sample', b'test app')


def ssl(*args, data=None):
    return sp.run([SSL, *args], input=data, stdout=sp.PIPE, stderr=sp.PIPE, check=True).stdout


class BatteryTests(unittest.TestCase):
    def test_battery_refresh_detects_current_transport(self):
        reply = plistlib.dumps(dict(BatteryCurrentCapacity=0))
        with patch.object(e, 'bluetooth_batteries', return_value=[]), \
             patch.object(e, 'target', return_value=(A, 'USB')), \
             patch.object(e, 'tool', return_value='ideviceinfo'), \
             patch.object(e, 'run', return_value=sp.CompletedProcess([], 0, reply)) as run:
            report = e.batteries(dict(device=A))
            self.assertEqual(report['phone'], dict(percent=0, charging=False))
            self.assertEqual(report['link'], 'USB')
            self.assertNotIn('-n', run.call_args.args[0])

    def test_disconnected_phone_preserves_airpods(self):
        buds = [dict(name='AirPods', levels=dict(Left=0, Right=92, Case=70))]
        with patch.object(e, 'bluetooth_batteries', return_value=buds), \
             patch.object(e, 'target', side_effect=e.Problem('Offline')):
            report = e.batteries(dict(device=A))
            self.assertEqual(report['accessories'], buds)
            self.assertIsNone(report['phone'])

    def test_connected_accessories_and_hid_fallback(self):
        report = dict(SPBluetoothDataType=[dict(device_connected=[
            {'AirPods': {'device_batteryLevelLeft': '0%', 'device_batteryLevelRight': '76 %',
                         'device_batteryLevelCase': '101 %'}},
            {'Keyboard': {}},
        ], device_not_connected=[{'Offline': {'device_batteryLevelMain': '10%'}}])])
        hid = plistlib.dumps([dict(Product='Keyboard', Transport='Bluetooth', BatteryPercent=84)])
        with patch.object(e, 'run', side_effect=[sp.CompletedProcess([], 0, json.dumps(report).encode()),
                                                sp.CompletedProcess([], 0, hid)]):
            self.assertEqual(e.bluetooth_batteries(), [
                dict(name='AirPods', levels={'Left': 0, 'Right': 76}),
                dict(name='Keyboard', levels={'Battery': 84}),
            ])

    def test_phone_battery_over_wifi(self):
        response = sp.CompletedProcess([], 0, plistlib.dumps(
            dict(BatteryCurrentCapacity=49, BatteryIsCharging=True)))
        with patch.object(e, 'bluetooth_batteries', return_value=[]), \
             patch.object(e, 'tool', return_value='ideviceinfo'), \
             patch.object(e, 'run', return_value=response) as run:
            self.assertEqual(e.batteries(dict(device=A, link='Wi-Fi'))['phone'],
                             dict(percent=49, charging=True))
            self.assertIn('-n', run.call_args.args[0])


class Worker(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.t = tempfile.TemporaryDirectory()
        cls.d = Path(cls.t.name)
        cls.key = cls.d / 'k.pem'
        cls.crt = cls.d / 'cert.pem'
        cls.p12 = cls.d / 'test.p12'
        ssl('req','-x509','-newkey','rsa:2048','-nodes','-days','8','-subj','/CN=Demo',
            '-keyout',cls.key,'-out',cls.crt)
        ssl('pkcs12','-export','-in',cls.crt,'-inkey',cls.key,'-out',cls.p12,
            '-passout','stdin',data=(PW + '\n').encode())
        cls.der = ssl('x509','-in',cls.crt,'-outform','DER')
        cls.profile = cls.d / 'ok.mobileprovision'
        cls.app = cls.d / "A $(echo hello) ' Test.ipa"
        cls.tools = {'openssl':[SSL]}
        for name in ('idevice_id', 'zsign', 'ideviceinstaller'):
            cls.tools[name] = [str(cls.d / name)]
        cls.p = patch.object(e, 'TOOLS', cls.tools)
        cls.p.start()

    @classmethod
    def tearDownClass(cls):
        cls.p.stop()
        cls.t.cleanup()

    def provision(self, **kw):
        doc = dict(Entitlements={'application-identifier':'TEAM.*'},
                   DeveloperCertificates=[self.der], ProvisionedDevices=[A],
                   ExpirationDate=dt.datetime.now(dt.timezone.utc).replace(tzinfo=None) + dt.timedelta(days=3))
        doc.update(kw)
        self.profile.write_bytes(ssl('smime','-sign','-binary','-nodetach','-outform','DER',
            '-signer',self.crt,'-inkey',self.key,data=plistlib.dumps(doc)))

    def stub(self, name, body):
        path = self.d / name
        path.write_text('#!' + sys.executable + '\nimport sys,os,subprocess,zipfile,shutil,pathlib\nfrom pathlib import Path\na=sys.argv[1:]\n' + body)
        path.chmod(0o700)

    def setUp(self):
        self.provision()
        ipa(self.app)
        self.stub('idevice_id', f"""if len(a)==2: print('My iPhone')
elif a==['-n']: print('{A}'); print('{B}')
elif a==['-l']: print('{B}')
""")
        self.stub('zsign', f"""
assert {PW!r} not in ' '.join(a)
src=a[-1]
out=a[a.index('-o')+1]
assert Path(src).is_file() and Path(src).parent.samefile(os.getcwd())
cert=a[a.index('-k')+1]
subprocess.run([{SSL!r},'pkcs12','-in',cert,'-noout','-passin','stdin'],
    input=(a[a.index('-p')+1]+'\\n').encode(),check=True)
shutil.copyfile(src,out)
with zipfile.ZipFile(out,'a') as z:
    z.write(a[a.index('-m')+1],'Payload/Sample.app/embedded.mobileprovision')
    z.writestr('Payload/Sample.app/_CodeSignature/CodeResources',b'resources')
""")
        self.stub('ideviceinstaller', f"""
assert a[:4]==['-u','{A}','-n','install'] and Path(a[4]).is_file()
print('Install: Installing (57%)\\rInstall: Complete')
""")
        self.req = dict(action='validate',device=A.lower(),password=PW,ipa=str(self.app),
                        p12=str(self.p12),provision=str(self.profile))
        self.events = []
        self.emitter = patch.object(e,'emit',lambda event,**kw:self.events.append((event,kw)))
        self.emitter.start()

    def tearDown(self):
        self.emitter.stop()

    def install(self):
        output = e.execute(self.req)
        self.assertTrue(output['expires'] > int(dt.datetime.now(dt.timezone.utc).timestamp()))
        return e.execute(dict(self.req,action='install',digest=output['digest']))

    def file_request(self):
        req = dict(self.req, action='export', expectedBundle='com.example.sample')
        del req['device']
        return req

    def certificate_zip(self, entries):
        filename=self.d/'Identity.ZIP'
        with zipfile.ZipFile(filename,'w',zipfile.ZIP_DEFLATED) as z:
            for name,data in entries.items():
                z.writestr(name,data)
        return filename

    def test_nested_zip_autofill(self):
        path=self.certificate_zip({'sign/My.P12':self.p12.read_bytes(),'sign/Phone.mobileprovision':self.profile.read_bytes(),
              'sign/Password.txt':('\ufeffP12 Password: '+PW+'\r\n').encode(),
              '__MACOSX/._Copy.p12':b'ignored','sign/._Phone.mobileprovision':b'ignored'})
        result=e.read_identity_zip(path)
        self.assertEqual(result,dict(p12=self.p12.read_bytes(),profile=self.profile.read_bytes(),password=PW))
        self.assertNotIn(PW,str(self.events))

    def test_zip_binary_pipe(self):
        path=self.certificate_zip({'cert.p12':self.p12.read_bytes(),'password.txt':PW.encode('utf-16')})
        process=sp.run([sys.executable,'-I','-B',e.__file__,'--identity-zip'],
                       input=json.dumps(dict(path=str(path))).encode(),capture_output=True,check=True)
        self.assertEqual(plistlib.loads(process.stdout)['password'], PW)
        self.assertNotIn(PW.encode(),process.stderr)
        self.assertIn('profile',plistlib.loads(process.stdout)['note'])

    def test_zip_one_plain_file_no_profile(self):
        path=self.certificate_zip({'certificate.p12':self.p12.read_bytes(),'Info.txt':PW+'\n'})
        result=e.read_identity_zip(path)
        self.assertEqual(result['password'], PW)
        self.assertNotIn('profile',result)

    def test_zip_wrong_absent_or_conflicting_password(self):
        for item in [{},{'password.txt':'invalid'},{'password.txt':PW,'pass.txt':'conflict'}]:
            r=e.read_identity_zip(self.certificate_zip({'A.p12':self.p12.read_bytes(),**item}))
            self.assertNotIn('password',r)
            self.assertNotIn(PW,r['note'])
            self.assertEqual(r['p12'],self.p12.read_bytes())

    def test_zip_unsafe_ambiguous_and_bad_profile(self):
        for other in [{'../pass.txt':PW},{'/pass.txt':PW},{'second.p12':b'2'},
                     {'one.mobileprovision':b'1','two.mobileprovision':b'2'},
                     {'bad.mobileprovision':b'invalid'}]:
            with self.subTest(filename=next(iter(other))),self.assertRaises(e.Problem):
                e.read_identity_zip(self.certificate_zip({'one.p12':self.p12.read_bytes(),**other}))
        with self.assertRaisesRegex(e.Problem,'one P12'):
            e.read_identity_zip(self.certificate_zip({'password.txt':PW}))

    def test_zip_reject_symlink_corrupt_and_oversized_entry(self):
        path=self.certificate_zip({'cert.p12':b'not-real'})
        with zipfile.ZipFile(path,'a') as z:
            link=zipfile.ZipInfo('pwd.txt')
            link.external_attr=0o120777 << 16
            z.writestr(link,'../other')
        with self.assertRaisesRegex(e.Problem,'Unsafe'):
            e.read_identity_zip(path)
        path.write_bytes(b'not a zip')
        with self.assertRaisesRegex(e.Problem,'ZIP'):
            e.read_identity_zip(path)
        with self.assertRaisesRegex(e.Problem,'large'):
            e.read_identity_zip(self.certificate_zip({'one.p12':b'x'*((12<<20)+1)}))


    def exported(self):
        receipt = e.execute(dict(self.file_request(),destination=A))
        self.addCleanup(Path(receipt['output']).unlink,missing_ok=True)
        self.assertTrue(receipt['profile']['eligible'])
        return dict(action='signedTransfer',device=A.lower(),ipa=receipt['output'],
                    expectedBundle=receipt['bundle'],fingerprint=receipt['fingerprint'],
                    expires=receipt['profile']['expires'])

    def test_transfer_uses_export_and_selected_phone_without_resigning(self):
        transfer=self.exported()
        with patch.object(e,'sign',side_effect=AssertionError('no second signing')), \
             patch.object(e,'identity',side_effect=AssertionError('no second password')):
            self.assertEqual(e.execute(transfer),dict(bundle='com.example.sample',device=A.lower(),link='Wi-Fi'))
        self.assertEqual(e.digest_file(Path(transfer['ipa'])),transfer['fingerprint'])
        self.assertTrue(any(fields.get('percent')==57 for _,fields in self.events))

    def test_transfer_rechecks_file(self):
        transfer=self.exported()
        with Path(transfer['ipa']).open('ab') as f: f.write(b'changed')
        with patch.object(e,'install',side_effect=AssertionError()), self.assertRaisesRegex(e.Problem,'file changed'):
            e.execute(transfer)

    def test_transfer_rejects_unregistered_phone_expired_signer_and_other_id(self):
        transfer=self.exported()
        with patch.object(e,'install',side_effect=AssertionError()):
            for changes,why in [({'device':B},'include the selected'),({'expires':0},'expired'),
                                ({'expectedBundle':'com.example.other'},'ID changed')]:
                with self.subTest(changes=changes),self.assertRaisesRegex(e.Problem,why):
                    e.execute(dict(transfer,**changes))

    def test_transfer_cannot_switch_to_different_device_on_disconnect(self):
        transfer=self.exported()
        with patch.object(e,'ids',side_effect=[{A.lower():(A,'Wi-Fi')},{B.lower():(B,'USB')}]), self.assertRaisesRegex(e.Problem,'offline'):
            e.execute(transfer)

    def test_edit_validation(self):
        for entry in [dict(version='v1'),dict(bundle='a..b'),dict(bundle='one two'),
                      dict(name='../test'),dict(build='3.1.4.5'),dict(unsupported=True)]:
            with self.subTest(entry=entry), self.assertRaises(e.Problem):
                e.app_edits(entry,self.d)

    def test_all_devices_provision_consistent_in_validation_and_summary(self):
        self.provision(ProvisionedDevices=[],ProvisionsAllDevices=True)
        self.assertIn('expires',e.execute(self.req))
        self.assertTrue(e.execute(dict(action='profileInfo',device=A,provision=str(self.profile)))['eligible'])

    def test_connections_and_profile_eligibility(self):
        routes={}
        self.assertEqual(e.ids(routes)[B.lower()][1],'USB')
        self.assertEqual(routes[B.lower()],['Wi-Fi','USB'])
        for device,included in [(A,True),(B,False)]:
            result=e.execute(dict(action='profileInfo',device=device,provision=str(self.profile)))
            self.assertIs(result['eligible'],included)
            self.assertEqual(result['allowed'],'*')

    def test_phone_details_scoped_to_device_and_app(self):
        def query(args,**kwargs):
            self.assertEqual(args[1:4],['-u',A,'-n'])
            if 'list' in args:
                self.assertEqual(args[4:],['list','--user','-b','com.example.sample','--xml'])
                result=[dict(CFBundleIdentifier='com.example.sample',CFBundleShortVersionString='3.1')]
            elif 'com.apple.mobile.battery' in args:
                result=dict(BatteryCurrentCapacity=85,BatteryIsCharging=True)
            elif 'com.apple.disk_usage' in args:
                result=dict(TotalDataAvailable=15350,TotalDataCapacity=42530)
            else:
                result=dict(DeviceName='Example',ProductType='iPhone17,1',ProductVersion='18.6',SerialNumber='private')
            return sp.CompletedProcess(args,0,stdout=plistlib.dumps(result))
        def devices(routes):
            routes[A.lower()]=['Wi-Fi']
            return {A.lower():(A,'Wi-Fi')}
        with patch.object(e,'ids',side_effect=devices),patch.object(e,'tool',side_effect=lambda key:key),patch.object(e,'run',side_effect=query):
            data=e.execute(dict(action='phoneInfo',device=A,details=True,bundle='com.example.sample'))
        self.assertEqual(data,dict(name='Example',model='iPhone17,1',os='18.6',link='Wi-Fi',routes=['Wi-Fi'],
            installed=True,installedVersion='3.1',available=15350,capacity=42530,percent=85,charging=True,bluetooth='Unknown'))

    def test_bluetooth_needs_a_matching_address(self):
        data={'SPBluetoothDataType':[{'device_connected':[{'iPhone':{'device_address':'22:33:44:55:66:77'}}]}]}
        with patch.object(e,'run',return_value=sp.CompletedProcess([],0,stdout=json.dumps(data).encode())):
            self.assertEqual(e.bt_connection('22-33-44-55-66-77'),'Connected')
            self.assertEqual(e.bt_connection('11-33-44-55-66-77'),'Unknown')
            self.assertEqual(e.bt_connection(None),'Unknown')


    def test_export_preserves_source_and_does_not_use_phone(self):
        original = self.app.read_bytes()
        with patch.object(e, 'target', side_effect=AssertionError('device')), \
             patch.object(e, 'install', side_effect=AssertionError('install')):
            result = e.execute(self.file_request())
        out = Path(result['output'])
        try:
            self.assertEqual(result['bundle'], 'com.example.sample')
            self.assertEqual(out, self.app.with_name(self.app.stem + '-signed.ipa'))
            self.assertEqual(e.inspect_ipa(out, self.profile.read_bytes())[0], result['bundle'])
            self.assertEqual(original, self.app.read_bytes())
            self.assertNotIn(PW, str(self.events))
        finally:
            out.unlink()

    def test_export_saved_identity_does_not_replace_prior_copy(self):
        prior = self.app.with_name(self.app.stem + '-signed.ipa')
        prior.write_bytes(b'keep me')
        self.addCleanup(prior.unlink)
        auth = e.execute(self.req)
        with patch.object(e, 'target', side_effect=AssertionError('device')), \
             patch.object(e, 'install', side_effect=AssertionError('install')):
            result = e.execute(dict(self.req, action='export', digest=auth['digest']))
        out = Path(result['output'])
        self.addCleanup(out.unlink)
        self.assertEqual(out.name, self.app.stem + '-signed-2.ipa')
        self.assertEqual(prior.read_bytes(), b'keep me')

    def test_export_rejects_changed_saved_identity(self):
        with self.assertRaisesRegex(e.Problem, 'changed'):
            e.execute(dict(self.req, action='export', digest='wrong'))

    def test_export_rejects_changed_ipa(self):
        with self.assertRaisesRegex(e.Problem, 'changed after review'):
            e.execute(dict(self.file_request(), expectedBundle='changed.ipa'))
        self.assertFalse(list(self.d.glob('*-signed*.ipa')))

    def test_export_rejects_invalid_credentials(self):
        with self.assertRaisesRegex(e.Problem, 'password'):
            e.execute(dict(self.file_request(), password='no'))
        self.provision(DeveloperCertificates=[b'other'])
        with self.assertRaisesRegex(e.Problem, 'do not match'):
            e.execute(self.file_request())
        self.assertFalse(list(self.d.glob('*-signed*.ipa')))

    def test_export_fails_before_publish(self):
        self.stub('zsign', 'sys.exit(1)')
        with self.assertRaisesRegex(e.Problem, 'Signing failed'):
            e.execute(self.file_request())
        self.assertFalse(list(self.d.glob('*-signed*.ipa')))

    def test_review_does_not_sign_or_query_device(self):
        with patch.object(e, 'identity', side_effect=AssertionError('identity')), \
             patch.object(e, 'target', side_effect=AssertionError('device')), \
             patch.object(e, 'sign', side_effect=AssertionError('sign')), \
             patch.object(e, 'install', side_effect=AssertionError('install')):
            result = e.execute({'action':'inspect','ipa':str(self.app)})
            self.assertEqual(result['bundle'], 'com.example.sample')
            self.assertTrue(any('preview' in data for event, data in self.events))

    def test_review_rejects_non_ipa(self):
        with self.assertRaisesRegex(e.Problem, 'local IPA'):
            e.execute({'action':'inspect','ipa':str(self.crt)})

    def test_guard_changed_bundle_before_signing(self):
        self.req['expectedBundle'] = 'com.example.other'
        with patch.object(e,'sign',side_effect=AssertionError('must not sign')), self.assertRaisesRegex(e.Problem,'changed after review'):
            self.install()

    def test_declared_app_preview(self):
        icon = base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jRZkAAAAASUVORK5CYII=')
        root = 'Payload/Sample.app/'
        info = dict(CFBundleDisplayName='Demo', CFBundleIdentifier='com.example.map',
                    CFBundleExecutable='Sample', CFBundleIconFiles=['DemoIcon'])
        with zipfile.ZipFile(self.app, 'w') as archive:
            archive.writestr(root+'Info.plist', plistlib.dumps(info))
            archive.writestr(root+'Sample', b'fixture')
            archive.writestr(root+'DemoIcon@3x.png', icon)
        result = self.install()
        previews = [value['preview'] for event, value in self.events if 'preview' in value]
        self.assertEqual(result['bundle'], 'com.example.map')
        self.assertEqual(previews, [dict(name='Demo', icon=base64.b64encode(icon).decode('ascii'))])

    def test_wireless(self):
        original = self.app.read_bytes()
        self.assertEqual(self.install(),dict(bundle='com.example.sample',link='Wi-Fi'))
        self.assertIn(('status',dict(text='Installing',percent=57)), self.events)
        self.assertEqual(original,self.app.read_bytes())

    def test_discovery(self):
        devices = e.execute(dict(action='devices'))['devices']
        self.assertEqual(len(devices),2)
        self.assertEqual([x['link'] for x in devices],['Wi-Fi','USB'])
        self.assertEqual(devices[0]['name'], 'My iPhone')

    def test_usb(self):
        self.stub('idevice_id',f"print('{A}')")
        self.stub('ideviceinstaller',f"assert a[:3]==['-u','{A}','install']\nprint('Install: Complete')")
        self.assertEqual(self.install()['link'],'USB')

    def test_wrong_password(self):
        with self.assertRaisesRegex(e.Problem,'password'):
            e.execute(dict(self.req,password='wrong'))

    def test_other_device(self):
        with self.assertRaisesRegex(e.Problem,'include'):
            e.execute(dict(self.req,device=B))

    def test_expired(self):
        self.provision(ExpirationDate=dt.datetime(2020,1,1))
        with self.assertRaisesRegex(e.Problem,'expired'):
            e.execute(self.req)

    def test_invalid_profile(self):
        self.profile.write_bytes(b'not a CMS file')
        with self.assertRaisesRegex(e.Problem,'signature'):
            e.execute(self.req)

    def test_mismatch(self):
        self.provision(DeveloperCertificates=[b'other'])
        with self.assertRaisesRegex(e.Problem,'do not match'):
            e.execute(self.req)

    def test_bundle(self):
        self.provision(Entitlements={'application-identifier':'TEAM.org.other.*'})
        with self.assertRaisesRegex(e.Problem,'cover'):
            self.install()

    def test_exact_profile_preserves_original_bundle(self):
        self.provision(Entitlements={'application-identifier':'TEAM.org.other.app'})
        self.assertEqual(self.install()['bundle'], 'com.example.sample')

    def test_unsafe_zip(self):
        for item in ['../escape','/absolute','file/../path','payload/Sample.app/info.plist','a\\b']:
            ipa(self.app)
            with zipfile.ZipFile(self.app,'a') as z:
                z.writestr(item,b'bad')
            with self.assertRaisesRegex(e.Problem,'Unsafe'):
                e.inspect_ipa(self.app)

    def test_symlink(self):
        with zipfile.ZipFile(self.app,'a') as z:
            info=zipfile.ZipInfo('Payload/Sample.app/link')
            info.external_attr = 0o120777 << 16
            z.writestr(info,'/etc')
        with self.assertRaisesRegex(e.Problem,'Unsafe'):
            e.inspect_ipa(self.app)

    def test_disconnect_at_transfer(self):
        with patch.object(e,'ids',side_effect=[{A.lower():(A,'Wi-Fi')},{B.lower():(B,'USB')}]):
            with self.assertRaisesRegex(e.Problem,'offline'):
                self.install()

    def test_incomplete(self):
        self.stub('ideviceinstaller',"print('Install: Installing (100%)')")
        with self.assertRaisesRegex(e.Problem,'No install confirmation'):
            self.install()

    def test_error_overrides_success(self):
        self.stub('ideviceinstaller',"print('Install: Complete\\nERROR: 0xe8008015')")
        with self.assertRaisesRegex(e.Problem,'rejected'):
            self.install()

    def test_files_changed(self):
        with self.assertRaisesRegex(e.Problem,'changed'):
            e.execute(dict(self.req,action='install',digest='wrong'))

    def test_sensitive_input_not_echoed(self):
        bad = dict(self.req, password=PW + 'wrong')
        with patch.object(e.sys, 'stdin', __import__('io').StringIO(json.dumps(bad))):
            self.assertEqual(e.main(),1)
        self.assertNotIn(PW, str(self.events))
        self.assertEqual(self.events[-1][0], 'failure')

    def test_install_exit_code(self):
        self.stub('ideviceinstaller',"print('Install: Complete')\nsys.exit(7)")
        with self.assertRaisesRegex(e.Problem,'No install confirmation'):
            self.install()

    def test_install_error_without_exit_code(self):
        self.stub('ideviceinstaller',"print('ERROR: Could not connect')")
        with self.assertRaisesRegex(e.Problem,'No install confirmation'):
            self.install()

    def test_failed_sign(self):
        self.stub('zsign','sys.exit(1)')
        with self.assertRaisesRegex(e.Problem,'Signing failed'):
            self.install()

    def test_no_profile_in_output(self):
        self.stub('zsign',"shutil.copyfile(a[-1],a[a.index('-o')+1])")
        with self.assertRaisesRegex(e.Problem,'embedded'):
            self.install()


if __name__ == '__main__':
    unittest.main()
