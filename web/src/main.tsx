import { render } from 'preact';
import { configureUi } from '@studioapps/ui';
import { App } from './app';
import { navigate } from './router';
import { BASE } from './studio';
import { startTheme } from './theme';

configureUi({ navigate, prefsPrefix: 'ls_ui_', basePath: BASE });
startTheme();
render(<App />, document.getElementById('app')!);
