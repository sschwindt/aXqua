Installation & Configuration
============================

Before installing, check what the computer needs and which steps need an administrator, on Linux and on Windows (:doc:`requirements`). A working aXqua installation consists of four parts, which are installed in this order:

#. **QGIS and the aXqua plugin**, which is the user interface (:doc:`qgis-plugin`).
#. **Simulation software**, which is TELEMAC and optionally OpenFOAM. aXqua writes the input files for these codes and starts them, but does not contain them (:doc:`simulation-software`).
#. **The plugin setup**, which tells aXqua where the simulation software is installed on the computer in use (:doc:`plugin-setup`).
#. **Postprocessors**, which are VisIt and ParaView for three-dimensional figures. They are optional (:doc:`postprocessors`).

On a remote Linux computer without administrator rights, reached over ``ssh``, :doc:`remote-ssh` goes through the same parts in one walk.

.. admonition:: Watch this Tutorial on YouTube
   :class: tip dropdown

   .. raw:: html

      <div class="video-embed">
        <iframe
          src="https://www.youtube.com/embed/C3fWplQX5VE"
          title="Installing aXqua: QGIS Plugin and Python Backend"
          loading="lazy"
          allow="accelerometer; autoplay; clipboard-write; encrypted-media; gyroscope; picture-in-picture; web-share"
          referrerpolicy="strict-origin-when-cross-origin"
          allowfullscreen>
        </iframe>
      </div>

   `Open the tutorial on YouTube <https://youtu.be/C3fWplQX5VE>`_.

.. toctree::
   :maxdepth: 2

   requirements
   qgis-plugin
   simulation-software
   plugin-setup
   postprocessors
   remote-ssh
