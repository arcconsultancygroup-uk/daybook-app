import Foundation
import LocalAuthentication

// The host Mac checks its current user's Touch ID or account password.
let context = LAContext()
let policy = LAPolicy.deviceOwnerAuthentication
var problem: NSError?
guard context.canEvaluatePolicy(policy, error: &problem) else { exit(2) }
context.evaluatePolicy(policy, localizedReason: "Unlock your private Daybook on this Mac") { accepted, _ in
    exit(accepted ? 0 : 1)
}
RunLoop.main.run()
