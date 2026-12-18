import { render } from 'preact';
import { configureUi, startFit } from '@studioapps/ui';
import { App } from './app';
import { navigate } from './router';
import { BASE } from './studio';
import { startTheme } from './theme';

configureUi({ navigate, prefsPrefix: 'ls_ui_', basePath: BASE });
startTheme();
// Scaled to the window, like AstrologyStudio's Fit to screen.
startFit();
render(<App />, document.getElementById('app')!);
