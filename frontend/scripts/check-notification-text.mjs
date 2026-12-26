/**
 * Checks on the text shown to people in notifications.
 *
 * There is no test runner in this project, so this is a plain script:
 *   npm --prefix frontend run check:notifications
 *
 * It exists because the sanitiser once destroyed the only useful part of an error. A Salesforce
 * failure arrived as a payload in square brackets, the brackets were stripped, and the operator
 * was shown "Response content: }]." The same pass rewrote the word "my", which turned
 * "my.salesforce.com" into "the agent's.salesforce.com".
 */
import { translateErrorCodes } from '../src/utils/notificationUtils.js';

let failures = 0;

function check(name, actual, expectation) {
  const ok = typeof expectation === 'function' ? expectation(actual) : actual === expectation;
  if (!ok) {
    failures += 1;
    console.error(`FAIL  ${name}\n      got: ${actual}`);
  } else {
    console.log(`ok    ${name}`);
  }
}

const salesforceFailure =
  'Malformed request https://example-dev-ed.trailblaze.my.salesforce.com/services/data/v60.0/' +
  'sobjects/PermissionSetLicenseAssign/. Response content: [{\'message\': "Bello can\'t be assigned ' +
  'the Sales Console User permission set license, because Bello\'s user license doesn\'t support it.", ' +
  "'errorCode': 'FIELD_INTEGRITY_EXCEPTION', 'fields': ['AssigneeId']}]";

const translated = translateErrorCodes(salesforceFailure);
check('the reason Salesforce gave survives', translated, (t) => t.includes("user license doesn't support it"));
check('no leftover payload punctuation', translated, (t) => !t.includes('}]') && !t.includes("'errorCode'"));
check('it reads as a refusal', translated, (t) => t.startsWith('Salesforce rejected the change:'));

check(
  'a link is not rewritten',
  translateErrorCodes('See https://example-dev-ed.trailblaze.my.salesforce.com/lightning for details'),
  (t) => t.includes('my.salesforce.com') && !t.includes("the agent's.salesforce.com"),
);

check(
  'first-person prose is still softened',
  translateErrorCodes('I cannot do this and my analysis stopped'),
  "the agent cannot do this and the agent's analysis stopped",
);

check('a short tag is still removed', translateErrorCodes('[Coordinator] Something happened'), 'Something happened');
check('ordinary text is left alone', translateErrorCodes('The permission set was assigned successfully.'),
  'The permission set was assigned successfully.');
check('an error code is still translated', translateErrorCodes('INSUFFICIENT_ACCESS on the record'),
  'a permission is missing on the record');

console.log(failures ? `\n${failures} check(s) failed.` : '\nAll checks passed.');
process.exit(failures ? 1 : 0);
