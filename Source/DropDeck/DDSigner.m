#import "DDSigner.h"
#import <Security/Security.h>
#import <ServiceManagement/ServiceManagement.h>
#import <QuartzCore/QuartzCore.h>
#include <math.h>
#include <string.h>

static NSString *signingService(void) { return [NSBundle.mainBundle.bundleIdentifier stringByAppendingString:@".signing"]; }
static NSUserDefaults *prefs(void) { return NSUserDefaults.standardUserDefaults; }
static NSFileManager *files(void) { return NSFileManager.defaultManager; }
static NSString *root(void) {
    return [NSHomeDirectory() stringByAppendingPathComponent: [@"Library/Application Support" stringByAppendingPathComponent:NSBundle.mainBundle.bundleIdentifier]];
}
static NSString *pathFor(NSString *token) {
    return [root() stringByAppendingPathComponent:token];
}
static NSDictionary *keyQuery(NSString *account) {
    return @{(__bridge id)kSecClass:(__bridge id)kSecClassGenericPassword,
             (__bridge id)kSecAttrService:signingService(), (__bridge id)kSecAttrAccount:account};
}
static BOOL putKey(NSString *account, NSString *secret) {
    NSMutableDictionary *q = [keyQuery(account) mutableCopy];
    q[(__bridge id)kSecValueData] = [[@"." stringByAppendingString:secret] dataUsingEncoding:NSUTF8StringEncoding];
    q[(__bridge id)kSecAttrLabel] = @"DropDeck • Signing password";
    return SecItemAdd((__bridge CFDictionaryRef)q, NULL) == errSecSuccess;
}
static NSString *getKey(NSString *account) {
    NSMutableDictionary *q = [keyQuery(account) mutableCopy];
    q[(__bridge id)kSecReturnData] = @YES;
    CFTypeRef value = NULL;
    if (SecItemCopyMatching((__bridge CFDictionaryRef)q, &value) != errSecSuccess) return nil;
    NSString *s = [[NSString alloc] initWithData:(__bridge_transfer NSData *)value encoding:NSUTF8StringEncoding];
    return s.length ? [s substringFromIndex:1] : nil;
}
static void erase(NSString *token) {
    if (!token.length || ![[NSUUID alloc] initWithUUIDString:token]) return;
    SecItemDelete((__bridge CFDictionaryRef)keyQuery(token));
    [files() removeItemAtPath:pathFor(token) error:NULL];
}


// The only request channel is an anonymous pipe. No passwords in launch arguments.
static void startWorker(NSDictionary *request, DDReply reply) {
    dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED,0), ^{
        @autoreleasepool {
            NSDictionary *fail = @{@"event":@"failure", @"text":@"Worker unavailable. Check the Apple developer tools."};
            NSTask *task = [NSTask new];
            task.executableURL = [NSURL fileURLWithPath:@"/usr/bin/python3"];
            NSString *script = [NSBundle.mainBundle pathForResource:@"engine" ofType:@"py"];
            if (!script) { dispatch_async(dispatch_get_main_queue(), ^{ reply(fail); }); return; }
            task.arguments = @[@"-I", @"-B", @"-u", script];
            task.environment = @{@"HOME": NSHomeDirectory(), @"TMPDIR":NSTemporaryDirectory(),
                @"PATH":@"/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin", @"LC_ALL":@"C"};
            NSPipe *input = [NSPipe pipe], *output = [NSPipe pipe];
            task.standardInput = input;
            task.standardOutput = output;
            task.standardError = [NSFileHandle fileHandleWithNullDevice];
            NSData *payload = [NSJSONSerialization dataWithJSONObject:request options:0 error:NULL];
            if (!payload || ![task launchAndReturnError:NULL]) {
                dispatch_async(dispatch_get_main_queue(), ^{ reply(fail); }); return;
            }
            [input.fileHandleForWriting writeData:payload error:NULL];
            [input.fileHandleForWriting closeFile];
            NSMutableData *buf = [NSMutableData data];
            NSDictionary *terminal = nil;
            while (YES) {
                NSData *chunk = output.fileHandleForReading.availableData;
                if (!chunk.length) break;
                [buf appendData:chunk];
                while (buf.length) {
                    const char *p = buf.bytes;
                    const char *nl = memchr(p, '\n', buf.length);
                    if (!nl) break;
                    NSUInteger length = nl - p;
                    NSData *line = [buf subdataWithRange:NSMakeRange(0,length)];
                    [buf replaceBytesInRange:NSMakeRange(0,length+1) withBytes:NULL length:0];
                    NSDictionary *result = [NSJSONSerialization JSONObjectWithData:line options:0 error:NULL];
                    if (![result isKindOfClass:NSDictionary.class]) continue;
                    if ([result[@"event"] isEqual:@"status"]) {
                        dispatch_async(dispatch_get_main_queue(), ^{ reply(result); });
                    } else terminal = result;
                }
            }
            [task waitUntilExit];
            NSDictionary *answer = terminal ?: fail;
            if (task.terminationStatus != 0 && ![answer[@"event"] isEqual:@"failure"]) answer = fail;
            dispatch_async(dispatch_get_main_queue(), ^{ reply(answer); });
        }
    });
}


static NSString *identityKey(NSString *device) { return [@"identity." stringByAppendingString:device]; }
static NSString *phoneName(NSString *device) {
    return [prefs() stringForKey:[@"phone." stringByAppendingString:device]] ?: @"iPhone";
}
static void fail(DDReply reply, NSString *text) {
    reply(@{@"event":@"failure", @"text":text});
}
@implementation DDSigner
- (void)run:(NSDictionary *)request reply:(DDReply)reply {
    if (![@[@"inspect",@"devices",@"batteries",@"export",@"phoneInfo",@"profileInfo",@"signedTransfer"] containsObject:request[@"action"]]) {
        fail(reply,@"Unsupported request."); return;
    }
    startWorker(request,reply);
}
- (void)validate:(NSURL *)certificate profile:(NSURL *)profile password:(NSString *)password device:(NSString *)device reply:(DDReply)reply {
    if (!device.length || !certificate.isFileURL || !profile.isFileURL) {
        fail(reply,@"Select your iPhone, certificate and provisioning profile."); return;
    }
    NSString *token=NSUUID.UUID.UUIDString;
    NSString *dir=pathFor(token);
    NSString *pk=[dir stringByAppendingPathComponent:@"identity.p12"];
    NSString *mp=[dir stringByAppendingPathComponent:@"profile.mobileprovision"];
    NSDictionary *attrs=@{NSFilePosixPermissions:@0700};
    if (![files() createDirectoryAtPath:dir withIntermediateDirectories:YES attributes:attrs error:NULL] ||
        ![files() copyItemAtPath:certificate.path toPath:pk error:NULL] ||
        ![files() copyItemAtPath:profile.path toPath:mp error:NULL] ||
        ![files() setAttributes:@{NSFilePosixPermissions:@0600} ofItemAtPath:pk error:NULL] ||
        ![files() setAttributes:@{NSFilePosixPermissions:@0600} ofItemAtPath:mp error:NULL]) {
        erase(token); fail(reply,@"Choose local signing files that can be read."); return;
    }
    NSString *pw=password;

    startWorker(@{@"action":@"validate", @"p12":pk, @"provision":mp, @"password":pw, @"device":device}, ^(NSDictionary *r) {
        if ([r[@"event"] isEqual:@"status"]) return;

        if (!r[@"digest"] || !putKey(token,pw)) {
            erase(token); fail(reply,r[@"text"] ?: @"Could not save to your login Keychain."); return;
        }
        NSString *old=[prefs() dictionaryForKey:identityKey(device)][@"token"];
        NSDictionary *record=@{@"token":token,@"digest":r[@"digest"],@"expires":r[@"expires"],@"name":phoneName(device),
                               @"certificate":certificate.lastPathComponent};
        [prefs() setObject:record forKey:[@"identity." stringByAppendingString:device]];
        if (old) erase(old);

        reply(@{@"event":@"done"});
    });
}
- (void)forget:(NSString *)device {
    if (!device.length) return;
    erase([prefs() dictionaryForKey:identityKey(device)][@"token"]);
    [prefs() removeObjectForKey:identityKey(device)];
}
- (void)install:(NSURL *)ipa device:(NSString *)device bundle:(NSString *)bundle reply:(DDReply)reply {
    [self useIdentityFor:@"install" ipa:ipa device:device bundle:bundle edits:@{} reply:reply];
}
- (void)exportIPA:(NSURL *)ipa device:(NSString *)device bundle:(NSString *)bundle edits:(NSDictionary *)edits reply:(DDReply)reply {
    [self useIdentityFor:@"export" ipa:ipa device:device bundle:bundle edits:edits reply:reply];
}
- (void)useIdentityFor:(NSString *)action ipa:(NSURL *)ipa device:(NSString *)device bundle:(NSString *)bundle edits:(NSDictionary *)edits reply:(DDReply)reply {
    NSDictionary *s=[prefs() dictionaryForKey:identityKey(device)];
    if (!device.length || !s || !ipa.isFileURL || ![ipa.pathExtension.lowercaseString isEqual:@"ipa"]) {
        fail(reply,@"Choose a local IPA and save a signing identity first."); return;
    }
    NSString *token=s[@"token"];
    if (!token.length || ![[NSUUID alloc] initWithUUIDString:token] || !s[@"digest"]) {
        fail(reply,@"Choose your signing files again."); return;
    }
    NSString *pw=getKey(token);
    if (!pw) { fail(reply,@"Unlock your Keychain or save your signing files again."); return; }
    NSString *dir=pathFor(token);
    startWorker(@{@"action":action, @"edits":edits, @"destination":device, @"ipa":ipa.path, @"expectedBundle":bundle, @"device":device, @"password":pw,
                  @"p12":[dir stringByAppendingPathComponent:@"identity.p12"],
                  @"provision":[dir stringByAppendingPathComponent:@"profile.mobileprovision"],
                  @"digest":s[@"digest"]}, reply);
}
@end
