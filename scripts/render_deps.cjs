// Resolve only the rendering dependencies. No install or network access here.
const path = require('node:path'), fs = require('node:fs'), os = require('node:os');
const home = os.homedir(), cache = process.env.GP_CRAFT_RENDER_CACHE;
function load(name) {
  return require(require.resolve(name, {paths:[path.resolve(__dirname,'..'), cache].filter(Boolean)}));
}
const alphaTab = load('@coderline/alphatab');
const {chromium} = load('playwright-core');
function findBrowser() {
  const bins = [process.env.CHROMIUM, chromium.executablePath()];
  for (const root of [process.env.PLAYWRIGHT_BROWSERS_PATH, path.join(home,'.cache','ms-playwright'),
                      cache && path.join(cache,'ms-playwright'),cache]) {
    if(!root || !fs.existsSync(root))continue;
    for(const dir of fs.readdirSync(root).filter(s=>s.startsWith('chromium')).sort().reverse())
      for(const rel of ['chrome-headless-shell-linux64/chrome-headless-shell','chrome-linux64/chrome',
                        'chrome-linux/chrome','chrome-linux/headless_shell'])
        bins.push(path.join(root,dir,rel));
  }
  for(const root of (process.env.PATH||'').split(path.delimiter))
    for(const cmd of ['chromium','chromium-browser','google-chrome'])bins.push(path.join(root,cmd));
  return bins.find(p=>p&&fs.existsSync(p));
}
const executablePath = findBrowser();
module.exports = {alphaTab, chromium, executablePath};
if(require.main===module){
  if(!alphaTab.importer.ScoreLoader||!executablePath)throw Error('Missing renderer. Run npm run setup.');
  chromium.launch({executablePath, headless:true}).then(async b=>{
    try {
      const page = await b.newPage({offline:true});
      await page.setContent('<p>PDF</p>');
      console.log('alphaTab loaded. Chromium', b.version(), 'PDF bytes', (await page.pdf()).length);
    } finally {await b.close();}
  }).catch(err=>{console.error(err);process.exitCode=1;});
}
