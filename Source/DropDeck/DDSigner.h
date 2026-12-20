#import <Cocoa/Cocoa.h>

NS_ASSUME_NONNULL_BEGIN
typedef void (^DDReply)(NSDictionary<NSString *, id> *event);
@interface DDSigner : NSObject
- (void)run:(NSDictionary<NSString *, id> *)request reply:(DDReply)reply NS_SWIFT_NAME(run(_:reply:));
- (void)validate:(NSURL *)certificate profile:(NSURL *)profile password:(NSString *)password device:(NSString *)device reply:(DDReply)reply NS_SWIFT_NAME(validate(_:profile:password:device:reply:));
- (void)install:(NSURL *)ipa device:(NSString *)device bundle:(NSString *)bundle reply:(DDReply)reply NS_SWIFT_NAME(install(_:device:bundle:reply:));
- (void)exportIPA:(NSURL *)ipa device:(NSString *)device bundle:(NSString *)bundle edits:(NSDictionary<NSString *,NSString *> *)edits reply:(DDReply)reply NS_SWIFT_NAME(exportIPA(_:device:bundle:edits:reply:));
- (void)forget:(NSString *)device NS_SWIFT_NAME(forget(_:));
@end
NS_ASSUME_NONNULL_END
