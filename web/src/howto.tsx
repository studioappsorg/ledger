/**
 * How to do what each screen is for: up to three short steps, and a thing or two that's good to
 * know. Shown in the right panel. Plain words, and the exact words on the buttons.
 */

interface HowTo { steps?: string[]; good?: string[] }

/** Most specific first: the first that matches is used. */
const HOW_TO: Array<[screen: RegExp, help: HowTo]> = [
  [/^\/(invoices|quotes|credit-notes)\/new/, {
    steps: ['Choose the customer.', 'Add a line for each thing: what it is, how many and the price.', 'Press Save draft. You can check it before it goes.'],
    good: ['Sell the same things often? Add them under Items, and they fill themselves in.'],
  }],
  [/^\/(bills|supplier-credits)\/new/, {
    steps: ['Choose the supplier.', 'Copy the lines and the date from their bill.', 'Press Save draft, then attach their PDF.'],
  }],
  [/^\/[a-z-]+\/[^\/]+\/edit/, {
    steps: ['Change what you need to.', 'Press Save draft.'],
  }],
  [/^\/invoices\/.+/, {
    steps: ['Check it, then press Approve. That gives it a number.', 'Press Email to send it.', 'When the money arrives, press Record a payment.'],
    good: ['Made a mistake after approving? Void it or credit it, then enter it again.'],
  }],
  [/^\/quotes\/.+/, {
    steps: ['Check it, then press Approve.', 'Press Email to send it.', 'When they say yes, press Accepted.'],
  }],
  [/^\/credit-notes\/.+/, {
    steps: ['Check it, then press Approve.', 'Press Apply to take it off an invoice.'],
  }],
  [/^\/supplier-credits\/.+/, {
    steps: ['Check it, then press Approve.', 'Press Apply to take it off a bill.'],
  }],
  [/^\/bills\/.+/, {
    steps: ['Check it against the paper one, then press Approve.', 'When you pay it, press Record a payment.'],
    good: ['Same bill every month? Press Repeat.'],
  }],
  [/^\/invoices/, {
    steps: ['Press New invoice.', 'Fill it in and save it.', 'Open it, press Approve, then Email.'],
    good: ['Click an invoice to record a payment or send a reminder.'],
  }],
  [/^\/quotes/, {
    steps: ['Press New quote.', 'Fill it in and save it.', 'Open it, press Approve, then Email.'],
    good: ['A quote becomes an invoice with one click.'],
  }],
  [/^\/credit-notes/, {
    steps: ['Press New credit note and choose the customer.', 'Put in what you are giving back.', 'Approve it, then apply it to their invoice.'],
    good: ['Use one when someone returns something or was charged too much.'],
  }],
  [/^\/supplier-credits/, {
    steps: ['Enter the credit your supplier gave you.', 'Approve it, then apply it to their bill.'],
  }],
  [/^\/bills/, {
    steps: ['Press New bill when one arrives.', 'Copy in the lines and the due date.', 'When you pay it, open it and press Record a payment.'],
    good: ['Paid on the spot? Use Spend money instead.'],
  }],
  [/^\/overdue/, {
    steps: ['Tick who to remind.', 'Send the reminders.'],
    good: ['Each person gets one friendly email with their statement attached.'],
  }],
  [/^\/repeating/, {
    steps: ['Open an invoice or bill that is the same each time.', 'Press Repeat and choose how often.', 'Choose whether each one waits for you to check it.'],
  }],
  [/^\/money-in\/new/, {
    steps: ['Put in the date and which bank account it went into.', 'Say what it was for, and how much.', 'Press Save.'],
  }],
  [/^\/money-out\/new/, {
    steps: ['Put in the date and which bank account it came from.', 'Say what it was for, and how much.', 'Press Save, then add a photo of the receipt.'],
  }],
  [/^\/money-in/, {
    steps: ['Press Receive money.', 'Say who from, what for and how much.'],
    good: ['This is for money with no invoice. If you sent an invoice, record the payment there.'],
  }],
  [/^\/money-out/, {
    steps: ['Press Spend money.', 'Say who to, what for and how much.'],
    good: ['This is for things paid on the spot. If you have a bill to pay later, put it under Bills.'],
  }],
  [/^\/transactions/, {
    good: ['Entered it wrong? Void it and enter it again. The old one stays, marked void.'],
  }],
  [/^\/inbox/, {
    steps: ['Drop a photo or PDF of a receipt here.', 'Open it and say what it was for.', 'It joins your books with the picture attached.'],
    good: ['Not sure yet? Press Put aside.'],
  }],
  [/^\/bank\/rules/, {
    good: ['A rule records lines that keep coming up, like bank fees, so you don’t have to.', 'To make one, tick Always do this when you record a line.'],
  }],
  [/^\/bank\/import/, {
    steps: ['In your internet banking, download a statement (CSV, OFX or QIF).', 'Choose the file here.', 'Press Import.'],
    good: ['Importing the same file twice does no harm.'],
  }],
  [/^\/bank/, {
    steps: ['Press Bring in a statement and choose the file from your bank.', 'Look at each line here.', 'Match it, record it or ignore it.'],
    good: ['The coloured button is Ledger’s best guess.', 'When nothing is left, your books agree with your bank.'],
  }],
  [/^\/contacts\/.+/, {
    good: ['Statement shows what they owe. You can email it to them.'],
  }],
  [/^\/contacts/, {
    steps: ['Press Add a contact.', 'Put in their name and email.', 'Choose customer, supplier or both.'],
    good: ['Click someone to see what they owe.'],
  }],
  [/^\/items/, {
    steps: ['Press Add an item.', 'Put in its name and price.', 'Choose it on an invoice and the rest fills itself in.'],
  }],
  [/^\/reports\/tax/, {
    steps: ['Choose the dates for your return.', 'Copy each figure into the matching box on the return.', 'In Settings, lock the period so the figures stay put.'],
    good: ['Ledger works out the figures. You lodge the return yourself.'],
  }],
  [/^\/reports\/year-end/, {
    steps: ['Match your bank up to the last day of the year.', 'If you sell goods, enter your closing stock.', 'Send your accountant the files, then lock the year.'],
  }],
  [/^\/reports\/export/, {
    steps: ['Choose the year.', 'Download the files.', 'Email them to your accountant.'],
  }],
  [/^\/reports/, {
    steps: ['Choose a report.', 'Choose the dates.'],
    good: ['Looking cannot break anything.', 'Your accountant wants the files under For your accountant.'],
  }],
  [/^\/settings\/accounts/, {
    steps: ['Press Add an account.', 'Give it a name and choose what kind it is.'],
    good: ['The usual accounts are already here. Most people never change them.'],
  }],
  [/^\/settings\/users/, {
    steps: ['Put in their name and email.', 'Choose what they can do.', 'Send the invitation.'],
    good: ['An accountant can look at everything but change nothing.'],
  }],
  [/^\/settings\/designs/, {
    steps: ['Make a new design, or open one.', 'Change it until you like it.', 'Choose which papers use it.'],
    good: ['This is how your invoices and quotes look to customers.'],
  }],
  [/^\/settings\/opening-balances/, {
    steps: ['Choose the day you start using Ledger.', 'Copy in the balances from your old system.', 'Add the invoices and bills still unpaid.'],
    good: ['Starting a new business? Skip this.', 'Your accountant can give you these figures.'],
  }],
  [/^\/settings\/tax/, {
    steps: ['Say whether you are registered.', 'Choose how often you file.', 'Press Save.'],
    good: ['Not sure? Your accountant can tell you in a minute.'],
  }],
  [/^\/settings\/invoices/, {
    steps: ['Put in your address and phone.', 'Put your bank details in How to pay.', 'Press Save.'],
    good: ['These go on every quote and invoice.'],
  }],
  [/^\/settings\/email/, {
    good: ['This is how your invoices get to customers.'],
  }],
  [/^\/settings\/lock/, {
    steps: ['Choose the last day of the period you have finished.', 'Press Set lock date.'],
    good: ['Then nothing before that day can be changed by accident.'],
  }],
  [/^\/settings\/backups/, {
    steps: ['Press Download a backup now.', 'Keep the file somewhere safe.'],
  }],
  [/^\/settings\/books/, {
    steps: ['Press New set of books.', 'Give it a name and answer the questions.'],
    good: ['Only needed if you have more than one business.', 'A sample company lets you try things safely.'],
  }],
  [/^\/settings\/(account|server)/, {
    good: ['Most people never need this page.'],
  }],
  [/^\/settings/, {
    steps: ['Choose a tab.', 'Change what you need.', 'Press Save.'],
  }],
  [/^\/account/, {
    good: ['Two-factor login emails you a code each time. It keeps your books safer.'],
  }],
  [/^\/help/, {
    good: ['Click a question to see its answer.'],
  }],
  [/^\/$/, {
    steps: ['Got paid? Press Receive money.', 'Bought something? Press Spend money.', 'Look on the left for anything that needs doing.'],
    good: ['Being paid later? Send an invoice instead.'],
  }],
];

export function howTo(path: string): HowTo | undefined {
  return HOW_TO.find(([screen]) => screen.test(path))?.[1];
}

/** The numbered steps for this screen, then anything good to know. */
export function HowToPanel({ path }: { path: string }) {
  const help = howTo(path);
  if (!help) return null;
  return (
    <div class="howto">
      {help.steps && <ol class="howto__steps">{help.steps.map((s) => <li key={s}>{s}</li>)}</ol>}
      {help.good && help.steps && <h3>Good to know</h3>}
      {help.good && <ul class="howto__good">{help.good.map((g) => <li key={g}>{g}</li>)}</ul>}
    </div>
  );
}
