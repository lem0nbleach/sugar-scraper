{
  description = "sugarScraper: Instagram reel collector + yt-dlp downloader";

  inputs.nixpkgs.url = "github:NixOS/nixpkgs/nixos-unstable";

  outputs = { nixpkgs, ... }:
    let
      systems = [ "x86_64-linux" "aarch64-linux" "x86_64-darwin" "aarch64-darwin" ];
      forAllSystems = nixpkgs.lib.genAttrs systems;
    in
    {
      devShells = forAllSystems (system:
        let
          pkgs = import nixpkgs { inherit system; };
          python = pkgs.python3.withPackages (ps: with ps; [
            playwright
            yt-dlp
            tkinter
            pillow
          ]);
        in
        {
          default = pkgs.mkShell {
            packages = [
              python
              pkgs.playwright-driver.browsers
              pkgs.ffmpeg
            ];

            shellHook = ''
              browsers="${pkgs.playwright-driver.browsers}"
              if [ -d "$browsers/browsers" ]; then
                export PLAYWRIGHT_BROWSERS_PATH="$browsers/browsers"
              else
                export PLAYWRIGHT_BROWSERS_PATH="$browsers"
              fi
              export PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD=1
              export PYTHONPATH="$PWD''${PYTHONPATH:+:$PYTHONPATH}"
              export PATH="$PWD/bin:$PATH"

              echo "sugarScraper dev shell"
              python --version
              echo "    yt-dlp: $(yt-dlp --version)"
            '';
          };
        });
    };
}
