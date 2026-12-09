/** Boxes over the page: a form to fill in, or a question before something that matters. */

import { Modal } from '@studioapps/ui';
import { render, type ComponentChildren } from 'preact';
import { Button, Notice } from './ui';

/** A form in a box. `extra` goes beside Cancel, away from the main button. */
export function FormBox({ title, intro, action, busy, disabled, error, extra, wide, onSubmit, onClose, children }: {
  title: string;
  intro?: ComponentChildren;
  /** The main button's words. */
  action: string;
  busy?: boolean;
  disabled?: boolean;
  error?: string | null;
  extra?: ComponentChildren;
  /** Room for a table of lines. */
  wide?: boolean;
  onSubmit: (event: Event) => void;
  onClose: () => void;
  children: ComponentChildren;
}) {
  return (
    <Modal title={title} intro={intro} onClose={onClose}>
      <form class={`ui-modal__form${wide ? ' box--wide' : ''}`} onSubmit={onSubmit}>
        <div class="ui-modal__body">
          <div class="form">
            {error && <Notice tone="error">{error}</Notice>}
            {children}
          </div>
        </div>
        <div class="ui-modal__foot">
          <Button type="submit" variant="primary" busy={busy} disabled={disabled}>{action}</Button>
          <span class="row-actions">
            {extra}
            <Button onClick={onClose}>Cancel</Button>
          </span>
        </div>
      </form>
    </Modal>
  );
}

/** Ask before something that matters: `if (await ask('Void it?', 'Void')) …`. */
export function ask(question: string, yes: string, detail?: string): Promise<boolean> {
  return new Promise((resolve) => {
    const place = document.createElement('div');
    document.body.append(place);
    const answer = (ok: boolean) => {
      render(null, place);
      place.remove();
      resolve(ok);
    };
    render(
      <Modal title={question} onClose={() => answer(false)}>
        {detail && <div class="ui-modal__body"><p>{detail}</p></div>}
        <div class="ui-modal__foot">
          <Button variant="danger" onClick={() => answer(true)}>{yes}</Button>
          <Button onClick={() => answer(false)}>No, go back</Button>
        </div>
      </Modal>,
      place,
    );
  });
}
